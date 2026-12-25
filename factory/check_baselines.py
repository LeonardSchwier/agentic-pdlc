#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys

ESCAPE_BASELINE = ".factory/baseline.json"
HEALTH_BASELINE = ".factory/health-baseline.json"
DOCS_BASELINE = ".factory/docs-baseline.json"
ESLINT_SUPPRESSIONS = "eslint-suppressions.json"
PIN_PATHS = ("package.json", ".github/workflows", ".github/actions")
PIN = re.compile(r"^\+(?!\+\+).*agentic-pdlc", re.MULTILINE)


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)


def load_head(root, path):
    full = os.path.join(root, path)
    if not os.path.exists(full):
        return None
    with open(full, encoding="utf-8") as fh:
        return json.load(fh)


def load_base(root, base, path):
    proc = git(root, "show", f"{base}:{path}")
    if proc.returncode != 0:
        return None
    return json.loads(proc.stdout)


def escape_debt(data):
    return {rule: sum(paths.values()) for rule, paths in data.items()}


def eslint_debt(data):
    totals = {}
    for rules in data.values():
        for rule, entry in rules.items():
            totals[rule] = totals.get(rule, 0) + int(entry.get("count", 1))
    return totals


def health_debt(data):
    totals = {}
    for category, entries in data.items():
        totals[f"{category} entries"] = len(entries)
        for key, value in entries.items():
            totals[f"{category}: {key}"] = value
    return totals


def docs_debt(data):
    return {"problems": len(data.get("problems", []))}


BASELINES = (
    (ESCAPE_BASELINE, escape_debt),
    (ESLINT_SUPPRESSIONS, eslint_debt),
    (HEALTH_BASELINE, health_debt),
    (DOCS_BASELINE, docs_debt),
)


def growth(before, after):
    found = []
    for label, value in sorted(after.items()):
        if label not in before:
            if label.endswith(" entries") or ": " not in label:
                found.append(f"{label} is new at {value}")
            continue
        if value > before[label]:
            found.append(f"{label} grew from {before[label]} to {value}")
    return found


def pin_changed(root, base, head):
    diff = git(root, "diff", "-U0", base, head, "--", *PIN_PATHS).stdout
    return bool(PIN.search(diff))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="A baseline or suppression file may only shrink: fail when a pull request grows one."
    )
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    problems = []
    for path, reduce in BASELINES:
        try:
            after = load_head(root, path)
            before = load_base(root, args.base, path)
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
            print(f"{path}: not valid baseline JSON ({error}). Regenerate it with the tool that owns it.")
            return 1
        if after is None:
            continue
        if before is None:
            print(f"{path}: new in this pull request, so there is nothing to compare it with")
            continue
        problems += [f"{path}: {item}" for item in growth(reduce(before), reduce(after))]
    if not problems:
        print("baseline check passed: no baseline or suppression file grew")
        return 0
    if pin_changed(root, args.base, args.head):
        print("This pull request changes the pinned agentic-pdlc version, so new baseline entries are allowed:")
        for problem in problems:
            print(f"  - {problem}")
        return 0
    print("Baseline check failed. A baseline records old debt and may only shrink:")
    for problem in problems:
        print(f"  - {problem}")
    print(
        "\nFix the new finding instead of recording it. Growth is allowed only in the pull request "
        "that moves the pinned agentic-pdlc version to one with a new rule."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
