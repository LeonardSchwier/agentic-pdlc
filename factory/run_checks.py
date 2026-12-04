#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = ["comments", "escape-hatches", "evidence", "fix-proof"]


def command(name, args):
    if name == "comments":
        return [sys.executable, os.path.join(HERE, "check_comments.py"), "--root", args.root]
    if name == "escape-hatches":
        return [sys.executable, os.path.join(HERE, "check_escape_hatches.py"), "--root", args.root]
    if name == "evidence":
        return [sys.executable, os.path.join(HERE, "check_pr_evidence.py")]
    if name == "fix-proof":
        cmd = [sys.executable, os.path.join(HERE, "fix_proof.py"), "--root", args.root, "--base", args.base]
        if args.test_command:
            cmd += ["--test-command", args.test_command]
        return cmd
    raise SystemExit(f"unknown check: {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the selected factory checks and fail if any of them fails.")
    parser.add_argument("--checks", default=",".join(ORDER))
    parser.add_argument("--root", default=".")
    parser.add_argument("--base", default="")
    parser.add_argument("--test-command", default="")
    args = parser.parse_args(argv)
    selected = [c.strip() for c in args.checks.split(",") if c.strip()]
    unknown = set(selected) - set(ORDER)
    if unknown:
        raise SystemExit(f"unknown check(s): {', '.join(sorted(unknown))}")
    is_pr = bool(args.base)
    failed = []
    for name in ORDER:
        if name not in selected:
            continue
        if name in ("evidence", "fix-proof") and not is_pr:
            print(f"::notice::{name}: runs on pull requests only", flush=True)
            continue
        print(f"::group::{name}", flush=True)
        code = subprocess.run(command(name, args)).returncode
        print("::endgroup::", flush=True)
        if code != 0:
            failed.append(name)
            print(f"::error::{name} failed")
    if failed:
        print(f"failed checks: {', '.join(failed)}")
        return 1
    print("all factory checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
