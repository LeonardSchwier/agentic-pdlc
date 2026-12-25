#!/usr/bin/env python3
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys

TEST_FILE = re.compile(
    r"(^|/)tests?/.*\.py$|(^|/)test_[^/]*\.py$|(^|/)[^/]*_test\.py$"
    r"|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)tests?/.*_test\.go$|(^|/)tests/[^/]+\.rs$"
    r"|(^|/)src/test/.*\.(kt|java)$"
)
FIX_TITLE = re.compile(r"^\s*fix(\((?P<scope>[^)]*)\))?!?:", re.IGNORECASE)
EXEMPT_SCOPES = {"deps", "deps-dev"}


def git(root, *args, check=True):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, check=check).stdout


def default_test_command(root, files):
    if any(f.endswith(".py") for f in files):
        return "python3 -m pytest -q {files}"
    if any(re.search(r"\.[cm]?[jt]sx?$", f) for f in files):
        return "npx vitest run {files}"
    if any(f.endswith("_test.go") for f in files):
        return "go test ./..."
    if any(f.endswith(".rs") for f in files):
        names = " ".join(f"--test {os.path.splitext(os.path.basename(f))[0]}" for f in files)
        return f"cargo test {names}"
    if os.path.exists(os.path.join(root, "gradlew")):
        return "./gradlew test"
    return None


def run_tests(command, files, root):
    cmd = command.replace("{files}", " ".join(shlex.quote(name) for name in files))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(cmd, cwd=root, shell=True, capture_output=True, text=True, env=env)
    tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:])
    return proc.returncode, tail


def changed(root, base, head):
    rows = git(root, "diff", "--name-status", "--no-renames", base, head).splitlines()
    result = []
    for row in rows:
        status, path = row.split("\t", 1)
        result.append((status, path))
    return result


def drop_bytecode(root, entries):
    for _, path in entries:
        cache = os.path.join(root, os.path.dirname(path), "__pycache__")
        if path.endswith(".py") and os.path.isdir(cache):
            shutil.rmtree(cache, ignore_errors=True)


def restore_base(root, base, entries):
    for status, path in entries:
        if status == "A":
            os.remove(os.path.join(root, path))
        else:
            git(root, "checkout", base, "--", path)
    drop_bytecode(root, entries)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="A fix PR must ship a test that fails on the base code and passes on the PR."
    )
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--root", default=".")
    parser.add_argument("--title", default=os.environ.get("PR_TITLE", ""))
    parser.add_argument("--test-command", default=os.environ.get("FIX_PROOF_TEST_COMMAND", ""))
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    match = FIX_TITLE.match(args.title)
    if not match:
        print(f"not a fix PR ({args.title!r}): nothing to prove")
        return 0
    if (match.group("scope") or "").lower() in EXEMPT_SCOPES:
        print("dependency update: the dependency audit and the full test suite are the proof")
        return 0
    if git(root, "status", "--porcelain").strip():
        print("the working tree must be clean before fix-proof runs")
        return 2
    entries = changed(root, args.base, args.head)
    tests = [p for s, p in entries if s != "D" and TEST_FILE.search(p)]
    production = [(s, p) for s, p in entries if not TEST_FILE.search(p)]
    if not tests:
        print("FAIL: this fix PR changes no test file.")
        print("Add a regression test that fails without the fix and passes with it.")
        return 1
    if not production:
        print("FAIL: this fix PR changes only tests, so there is no fix for them to prove.")
        return 1
    command = args.test_command or default_test_command(root, tests)
    if not command:
        print("FAIL: no test command known for these files; set FIX_PROOF_TEST_COMMAND.")
        return 1
    head_code, head_tail = run_tests(command, tests, root)
    print(f"head (with the fix): exit {head_code}\n{head_tail}\n")
    if head_code != 0:
        print("FAIL: the changed tests do not pass on the PR itself.")
        return 1
    try:
        restore_base(root, args.base, production)
        base_code, base_tail = run_tests(command, tests, root)
    finally:
        git(root, "checkout", args.head, "--", ".")
        drop_bytecode(root, production)
        git(root, "clean", "-fdq", "--", *[p for s, p in production if s == "D"], check=False)
    print(f"base (fix reverted, new tests kept): exit {base_code}\n{base_tail}\n")
    if base_code == 0:
        print("FAIL: the changed tests also pass without the fix, so they do not catch the bug.")
        print("Write a test that reproduces the bug: it must fail on the base code.")
        return 1
    print("fix proven: the tests fail without the fix and pass with it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
