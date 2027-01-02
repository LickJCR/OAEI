"""Cold starts for a pinned OmniRoute image, no ports, accounts or persistent state."""

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from run import check_variant, docker, probe


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--variant", type=Path)
    cli.add_argument("--mode", choices=("smoke", "immediate", "guard"), default="smoke")
    cli.add_argument("--batches", type=int, default=3)
    cli.add_argument("--count", type=int, default=8)
    options = cli.parse_args()
    root = options.root.resolve()
    parent = json.loads((root / "images.lock.json").read_text())["10"]["id"]
    image = check_variant(parent, options.variant) if options.variant else parent
    if docker("image", "inspect", image, "--format", "{{.Id}}") != image:
        raise ValueError("exact image required")
    options.out.mkdir(exist_ok=False, parents=True)
    if options.mode == "guard":
        for mode in ("backoff", "challenge", "empty", "repeated"):
            sample = probe(root, "04.01", image, mode)
            sample["time"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            sample["mode"] = mode
            (options.out / f"{mode}.json").write_text(json.dumps(sample, indent=2) + "\n")
            print(mode, sample["cases"]["guard"], flush=True)
        return
    for batch in range(1, options.batches + 1):
        rows = []
        start = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for i in range(options.count):
            t = time.monotonic()
            sample = probe(root, "04.01", image, options.mode)
            record = sample["cases"]["S0"]
            row = {k: record[k] for k in ("status", "echo", "up", "model", "path", "ms")}
            if "followup" in record:
                row["followup"] = {k: record["followup"][k] for k in ("status", "ok", "up", "ms")}
            if "error_hint" in record:
                row["error_hint"] = record["error_hint"]
            row["total_ms"] = round((time.monotonic() - t) * 1000)
            rows.append(row)
            print(batch, i + 1, row["status"], row["echo"], row["ms"], flush=True)
            report = {
                "group": "04.01",
                "image": image,
                "network": "none",
                "started": start,
                "completed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "batch": batch,
                "setup": sample["setup"],
                "first": rows,
            }
            (options.out / f"cold-{batch:02}.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
