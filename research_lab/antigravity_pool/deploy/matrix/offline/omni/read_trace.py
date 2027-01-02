"""Reduce the diagnostic sibling build's first-read events to numeric metadata."""

import argparse
import ast
import json
import re
from pathlib import Path


def collect(path, image, name, batches, delay):
    data = []
    lines = iter((path / f"{name}.log").read_text().splitlines())
    for batch in range(1, batches + 1):
        doc = json.loads((path / name / f"cold-{batch:02}.json").read_text())
        if (
            doc["network"] != "none"
            or doc["image"] != image
            or doc["setup"]["settle_ms"] != delay
            or len(doc["first"]) != 8
        ):
            raise ValueError("Wrong trace setup")
        samples = []
        for i, row in enumerate(doc["first"], 1):
            track = ast.literal_eval(next(lines))
            if len(track) != (6 if row.get("followup") else 3):
                raise ValueError("Missing read event")
            header = re.fullmatch(r"TRACK source 200 (\d+) true false false false", track[0])
            first = re.fullmatch(r"TRACK first (\d+)", track[1])
            last = re.fullmatch(r"TRACK last (\d+) 200 null false", track[2])
            summary = [batch, i, row["status"], row["echo"], row["ms"]]
            if (
                next(lines).split() != list(map(str, summary))
                or row["up"] != 1
                or not row["path"]
                or not row["model"]
                or not (header and first and last)
            ):
                raise ValueError("Mismatched first request")
            samples.append(
                {
                    "status": row["status"],
                    "echo": row["echo"],
                    "up": row["up"],
                    "declared": int(header[1]),
                    "read": int(first[1]),
                    "parsed_input": int(last[1]),
                    "ms": row["ms"],
                }
            )
        data.append({"started": doc["started"], "completed": doc["completed"], "first": samples})
    if next(lines, None) is not None:
        raise ValueError("Unexpected events")
    return data


def summarize(path):
    manifest = json.loads((path / "variant.json").read_text())
    image = manifest["image"]
    return {
        "parent": manifest["parent"],
        "image": image,
        "recipe": manifest["recipe"],
        "network": "none",
        "immediate": collect(path, image, "immediate", 2, 0),
        "ready": collect(path, image, "ready1", 1, 2500) + collect(path, image, "ready2", 1, 2500),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    args.output.write_text(json.dumps(summarize(args.path), indent=2) + "\n")
