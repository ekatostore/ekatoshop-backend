#!/usr/bin/env python3
"""
Replace every em dash (—) in the backend's Python code with a hyphen (-).

    python scripts/replace_em_dash.py --dry   # list what would change
    python scripts/replace_em_dash.py         # apply

Rules (same as the frontend's scripts/replace-em-dash.mjs):
  • a dash standing alone as a value ("—", '—')   → "-"
  • at either end of a value ("₵ —")               → "₵ -"
  • a dash in a sentence ("a — b", "a—b")          → "a - b"
Skips migrations/ (history that already ran — text already in the database is
converted by notifications/0014_replace_em_dashes). En dashes (–) are left alone.
"""
import pathlib
import re
import sys

EM = "\u2014"
RULES = [
    (re.compile(r"([\"'])\u2014([\"'])"), r"\1-\2"),               # "—" as a quoted value
    (re.compile(r" \u2014([\"'])"), r" -\1"),                        # "₵ —"
    (re.compile(r"([\"'])\u2014 "), r"\1- "),                        # "— note"
    (re.compile(r"^([ \t]*)\u2014[ \t]*$", re.M), r"\1-"),           # a value / line that is only a dash
    (re.compile(r"^([ \t]*)\u2014 ?", re.M), r"\1- "),                # starts with a dash
    (re.compile(r" ?\u2014$", re.M), " -"),                            # ends with a dash
    (re.compile(r" ?\u2014 ?"), " - "),                                # in a sentence
]


def convert(text: str) -> str:
    for pattern, repl in RULES:
        text = pattern.sub(repl, text)
    return text


def main() -> None:
    dry = "--dry" in sys.argv
    root = pathlib.Path(__file__).resolve().parent.parent
    files = dashes = 0
    for path in sorted((root / "apps").rglob("*.py")):
        if "migrations" in path.parts:
            continue
        # newline="" keeps each file's line endings exactly as they are
        with open(path, encoding="utf-8", newline="") as fh:
            before = fh.read()
        if EM not in before:
            continue
        n = before.count(EM)
        files += 1
        dashes += n
        if dry:
            print(f"{n:4}  {path.relative_to(root)}")
        else:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(convert(before))
    print(f"{'Would replace' if dry else 'Replaced'} {dashes} em dashes in {files} files."
          + (" Run without --dry to apply." if dry else ""))


if __name__ == "__main__":
    main()
