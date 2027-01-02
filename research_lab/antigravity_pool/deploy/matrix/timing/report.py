"""Render the protected OAEI sign-in report from the public fields of the ledger."""

import argparse
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE.parents[2] / "ledger/test-groups.json"
PHASES = ("baseline", "panel", "spot", "locale", "font", "rotation")
BATCHES = ((4, 5, 13, 16), (1, 3, 11, 12), (2, 6, 9, 15), (8, 10, 14, 17))
SUPPLEMENTS = {"spot": ((13, 15),), "rotation": ((13,),)}
FIELDS = {"phase", "code", "visit", "clicked_utc", "elapsed_ms", "outcome"}
LOCAL = timezone(timedelta(hours=8))


def validated(ledger, samples):
    """Require every ordered click, including failures. Never pass through arbitrary fields."""
    active = {n for batch in BATCHES for n in batch}
    groups = ledger["groups"] + ledger["deployment_variants"]
    if len(groups) != len(active) + 1 or {g["sequence"] for g in groups} != active | {
        7
    }:
        raise ValueError("Unexpected deployment inventory")
    rows = {}
    by_number = {}
    for group in groups:
        number, access = group["sequence"], group["access"]
        code = access["code"]
        if number == 7:
            continue
        if (
            not re.fullmatch(r"AGY-[0-9]{2}\.[0-9]{2}", code)
            or code in rows
            or access["port"] != 18500 + number
        ):
            raise ValueError("Invalid group mapping")
        prefix, _, name = access["full_name"].partition(" · ")
        first, _, second = name.partition(" / ")
        if prefix != code or not first or not second:
            raise ValueError("Incomplete display name")
        by_number[number] = code
        rows[code] = {"code": code, "first": first, "second": second, "visits": {}}
    expected = [
        (phase, by_number[n], visit)
        for phase in PHASES
        for batch in SUPPLEMENTS.get(phase, BATCHES)
        for visit in (1, 2)
        for n in batch
    ]
    if len(samples) != len(expected):
        raise ValueError("Incomplete measurements")
    previous = None
    for item, key in zip(samples, expected):
        if not isinstance(item, dict) or set(item) != FIELDS:
            raise ValueError("Unexpected sample fields")
        phase, code, visit = key
        if (
            type(item["visit"]) is not int
            or (item["phase"], item["code"], item["visit"]) != key
        ):
            raise ValueError("Wrong or duplicate phase, code or visit")
        outcome, elapsed = item["outcome"], item["elapsed_ms"]
        if type(elapsed) is not int or not 0 < elapsed <= 300000:
            raise ValueError("Invalid elapsed time")
        if outcome not in ("dashboard", "consent", "disconnected", "timeout"):
            raise ValueError("Unknown outcome")
        if (code == by_number[12]) != (outcome == "consent"):
            raise ValueError(
                "Do not count the Sub2API compliance prompt as a dashboard"
            )
        start = datetime.strptime(item["clicked_utc"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=UTC
        )
        if previous is not None and start <= previous:
            raise ValueError("Click order mismatch")
        previous = start
        pair = rows[code]["visits"].setdefault(phase, [])
        if visit == 2 and start < pair[0]["end"]:
            raise ValueError("Second click preceded the first observed outcome")
        pair.append(
            {
                "start": start,
                "end": start + timedelta(milliseconds=elapsed),
                "ms": elapsed,
                "outcome": outcome,
            }
        )
    for row in rows.values():
        for pair in row["visits"].values():
            for point in pair:
                point["time"] = (
                    point.pop("start")
                    .astimezone(LOCAL)
                    .isoformat(timespec="milliseconds")
                )
                point.pop("end")
    return sorted(rows.values(), key=lambda row: row["code"])


def render(ledger, samples):
    rows = validated(ledger, samples)
    data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    return (HERE / "page.html").read_text(encoding="utf-8").replace("@@DATA@@", data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    args.output.write_text(
        render(
            json.loads(args.ledger.read_bytes()),
            json.loads((HERE / "samples.json").read_bytes()),
        ),
        encoding="utf-8",
    )
