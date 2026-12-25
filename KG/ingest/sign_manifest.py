#!/usr/bin/env python3
"""Record that a human reviewed one file in reviewed/ (FORMATS.md manifest)."""
import argparse
import csv
import datetime
import sys
from pathlib import Path

import yaml


def count_rows(path):
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as f:
            return sum(1 for _ in csv.DictReader(f))
    return len(yaml.safe_load(path.read_text(encoding="utf-8")) or [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", help="name inside reviewed/, e.g. states.csv")
    ap.add_argument("--by", required=True, help="reviewer name")
    ap.add_argument("--notes", required=True, help="what you changed from the draft")
    ap.add_argument("--spec-dir", default="data/spec")
    args = ap.parse_args()

    root = Path(args.spec_dir)
    reviewed = root / "reviewed"
    path = reviewed / args.file
    if not path.is_file():
        sys.exit(f"not found: {path}")
    if "UNCLEAR" in path.read_text(encoding="utf-8"):
        sys.exit(f"{args.file} still contains UNCLEAR, not signing")

    design = yaml.safe_load((root / "design.yaml").read_text(encoding="utf-8"))
    manifest = reviewed / "manifest.yaml"
    entries = []
    if manifest.exists():
        entries = yaml.safe_load(manifest.read_text(encoding="utf-8")) or []
    entries = [e for e in entries if e["file"] != args.file]
    entry = {
        "file": args.file,
        "reviewed_by": args.by,
        "reviewed_on": datetime.date.today(),
        "spec_version": design["spec_version"],
        "rows": count_rows(path),
        "notes": args.notes,
    }
    entries.append(entry)
    manifest.write_text(yaml.safe_dump(entries, sort_keys=False, allow_unicode=True),
                        encoding="utf-8")
    print(f"signed {args.file}: {entry['rows']} rows")


if __name__ == "__main__":
    main()
