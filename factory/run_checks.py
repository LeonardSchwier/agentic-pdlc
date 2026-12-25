#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = ["comments", "escape-hatches", "baselines", "evidence", "fix-proof", "health", "docs"]
DEFAULT = ["comments", "escape-hatches", "baselines", "evidence", "fix-proof"]
NEEDS_BASE = ("baselines", "fix-proof")


def command(name, args):
    if name == "comments":
        return [sys.executable, os.path.join(HERE, "check_comments.py"), "--root", args.root]
    if name == "escape-hatches":
        return [sys.executable, os.path.join(HERE, "check_escape_hatches.py"), "--root", args.root]
    if name == "baselines":
        return [sys.executable, os.path.join(HERE, "check_baselines.py"), "--root", args.root, "--base", args.base]
    if name == "health":
        return [sys.executable, os.path.join(HERE, "check_health.py"), "--root", args.root]
    if name == "docs":
        return [sys.executable, os.path.join(HERE, "check_docs.py"), "--root", args.root]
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
    parser.add_argument("--checks", default=",".join(DEFAULT))
    parser.add_argument("--root", default=".")
    parser.add_argument("--base", default="")
    parser.add_argument("--test-command", default="")
    parser.add_argument("--pr-body", default="", help="file with the pull request body, to run the evidence check locally")
    parser.add_argument("--pr-title", default="", help="pull request title, to run fix-proof locally")
    args = parser.parse_args(argv)
    selected = [c.strip() for c in args.checks.split(",") if c.strip()]
    unknown = set(selected) - set(ORDER)
    if unknown:
        raise SystemExit(f"unknown check(s): {', '.join(sorted(unknown))}")
    env = dict(os.environ)
    if args.pr_body:
        with open(args.pr_body, encoding="utf-8") as fh:
            env["PR_BODY"] = fh.read()
        env.pop("GITHUB_EVENT_PATH", None)
    if args.pr_title:
        env["PR_TITLE"] = args.pr_title
    failed = []
    for name in ORDER:
        if name not in selected:
            continue
        if name in NEEDS_BASE and not args.base:
            print(f"::notice::{name}: needs --base, the commit the pull request starts from", flush=True)
            continue
        if name == "evidence" and not (args.base or args.pr_body):
            print("::notice::evidence: runs on pull requests, or locally with --pr-body FILE", flush=True)
            continue
        print(f"::group::{name}", flush=True)
        code = subprocess.run(command(name, args), env=env).returncode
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
