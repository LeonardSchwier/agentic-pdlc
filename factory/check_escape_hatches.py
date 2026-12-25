#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from repo_files import ignore_patterns, is_ignored, source_files, tracked_files

BASELINE = os.path.join(".factory", "baseline.json")

TEST_PATH = re.compile(
    r"(^|/)(tests?|e2e|__tests__|spec|androidTest|testFixtures)/"
    r"|(^|/)test_[^/]+\.py$|_test\.(py|go|rs)$|\.(test|spec)\.[cm]?[jt]sx?$|Test\.kt$"
)


def word(*parts):
    return "".join(parts)


RULES = [
    {
        "id": "focused-or-skipped-test",
        "scope": "code",
        "pattern": re.compile(
            r"\b(it|test|describe|suite|context|bench)\.(only|skip|todo|fixme|failing)\b"
            r"|\b(xit|xdescribe|xtest|fit|fdescribe)\s*\("
            r"|@pytest\.mark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail)\s*\("
            r"|@unittest\.(skip|skipIf|skipUnless|expectedFailure)\b"
            r"|#\[ignore\b|@(Ignore|Disabled)\b"
        ),
        "message": "A skipped or focused test hides a failure. Fix the test or the code it found; delete a test only when the behavior it covers is gone.",
    },
    {
        "id": "sleep-in-test",
        "scope": "test",
        "pattern": re.compile(
            r"\bwaitForTimeout\s*\(|\btime\.sleep\s*\(|\basyncio\.sleep\s*\(|\bThread\.sleep\s*\("
            r"|\bthread::sleep\s*\(|\bdelay\s*\(\s*\d|(^|[;&|\s])sleep\s+\d"
        ),
        "message": "A fixed sleep in a test is a race waiting to fail. Wait for the condition itself: an event, a locator assertion, a polled state with a deadline, or a fake clock.",
    },
    {
        "id": "ignored-failure",
        "scope": "ci",
        "pattern": re.compile(
            word("continue", r"-on-error:\s*true")
            + r"|\|\|\s*true\b|\|\|\s*:\s*($|[;)#])"
            + "|" + word("--no", "-verify")
            + r"|(^|[;&|\s])set\s+\+e\b"
        ),
        "message": "This makes a failing step look green. Let the step fail; if a command legitimately exits non-zero, test for the exact exit code you expect.",
    },
    {
        "id": "masked-exit-status",
        "scope": "ci",
        "unless_file": re.compile(r"\bpipefail\b|^\s*shell:\s*bash\b", re.MULTILINE),
        "pattern": re.compile(
            r"(?:\bnpm\s+(?:run\s+)?test\b|\bnpx\s+(?:vitest|jest|playwright)\b|\bpytest\b|\bunittest\b"
            r"|\bcargo\s+(?:test|clippy|check|build)\b|\bgo\s+test\b|\bgradlew\s+\w|\bmake\s+(?:test|check)\b)"
            r"[^|#]*(?<!\|)\|(?!\|)\s*(?:tee|grep|head|tail|sed|awk|cut|sort|wc)\b"
        ),
        "message": "A pipe returns the exit status of its last command, so a failed test or build looks green. Add `set -o pipefail`, or write the output to a file and print the part you need.",
    },
]


def is_ci_file(path, lang):
    return path.startswith(".github/workflows/") or lang == "shell" or path.startswith(".github/actions/")


def scan(root):
    patterns = ignore_patterns(root)
    files = dict(source_files(root))
    for path in tracked_files(root):
        if path.startswith((".github/workflows/", ".github/actions/")) and path.endswith((".yml", ".yaml")):
            if not is_ignored(path, patterns):
                files[path] = "yaml"
    findings = {}
    for path, lang in sorted(files.items()):
        try:
            with open(os.path.join(root, path), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        is_test = bool(TEST_PATH.search(path))
        text = "\n".join(lines)
        for rule in RULES:
            if "unless_file" in rule and rule["unless_file"].search(text):
                continue
            if rule["scope"] == "test" and not is_test:
                continue
            if rule["scope"] == "ci" and not is_ci_file(path, lang):
                continue
            if rule["scope"] == "code" and lang == "yaml":
                continue
            for number, line in enumerate(lines, 1):
                if rule["pattern"].search(line):
                    findings.setdefault(rule["id"], {}).setdefault(path, []).append((number, line.strip()))
    return findings


def load_baseline(root):
    path = os.path.join(root, BASELINE)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def counts(findings):
    return {rule: {path: len(hits) for path, hits in sorted(paths.items())} for rule, paths in sorted(findings.items())}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fail on skipped tests, sleeps in tests and ignored CI failures.")
    parser.add_argument("--root", default=".")
    parser.add_argument("--write-baseline", action="store_true", help="record today's findings as the shrink-only baseline")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    findings = scan(root)
    current = counts(findings)
    if args.write_baseline:
        os.makedirs(os.path.join(root, ".factory"), exist_ok=True)
        with open(os.path.join(root, BASELINE), "w", encoding="utf-8") as fh:
            json.dump(current, fh, indent=2, sort_keys=True)
            fh.write("\n")
        print(f"baseline written to {BASELINE}")
        return 0
    baseline = load_baseline(root)
    messages = {rule["id"]: rule["message"] for rule in RULES}
    failed = False
    for rule_id, paths in current.items():
        for path, count in paths.items():
            allowed = baseline.get(rule_id, {}).get(path, 0)
            if count > allowed:
                failed = True
                for number, text in findings[rule_id][path]:
                    print(f"{path}:{number}: {rule_id}: {text[:100]}")
                print(f"  {count} found, baseline allows {allowed}. {messages[rule_id]}\n")
    for rule_id, paths in baseline.items():
        for path, allowed in paths.items():
            count = current.get(rule_id, {}).get(path, 0)
            if count < allowed:
                failed = True
                print(
                    f"{BASELINE}: {rule_id} in {path} is down to {count} from {allowed}. "
                    f"Lower the baseline to {count} so it cannot grow back."
                )
    if not failed:
        print("escape hatch check passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
