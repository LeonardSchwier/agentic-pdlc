#!/usr/bin/env python3
import json
import os
import re
import sys

HEADING = re.compile(r"^#{1,6}\s+(.*)$")
COMMAND = re.compile(r"^\s*\$\s+\S", re.MULTILINE)
FENCE = re.compile(r"```.*?```", re.DOTALL)


def load_body():
    body = os.environ.get("PR_BODY")
    if body is not None:
        return body
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path and os.path.exists(event_path):
        with open(event_path, encoding="utf-8") as fh:
            return (json.load(fh).get("pull_request") or {}).get("body") or ""
    return ""


EXEMPT_AUTHOR = "dependabot[bot]"


def pr_author():
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path and os.path.exists(event_path):
        with open(event_path, encoding="utf-8") as fh:
            user = (json.load(fh).get("pull_request") or {}).get("user") or {}
            return user.get("login") or ""
    return ""


def evidence_section(body):
    lines = body.splitlines()
    in_fence = False
    start = None
    section = []
    for line in lines:
        is_fence = line.lstrip().startswith("```")
        heading = None if in_fence or is_fence else HEADING.match(line)
        if start is None:
            if heading and heading.group(1).strip().lower().startswith("evidence"):
                start = True
        elif heading and not line.startswith("###"):
            break
        else:
            section.append(line)
        if is_fence:
            in_fence = not in_fence
    return "\n".join(section) if start else None


def problems(body):
    if not body.strip():
        return ["the PR body is empty"]
    section = evidence_section(body)
    if section is None:
        return ["there is no '## Evidence' section"]
    fenced = " ".join(FENCE.findall(section))
    if not COMMAND.search(fenced):
        return ["the Evidence section has no fenced block with a `$ command` line followed by its real output"]
    found = []
    for block in FENCE.findall(section):
        if COMMAND.search(block) and len([ln for ln in block.strip("`").splitlines() if ln.strip()]) < 2:
            found.append("an evidence block shows a command without its output; paste what the command printed")
            break
    return found


def main():
    if pr_author() == EXEMPT_AUTHOR:
        print(f"evidence check skipped: the PR author is {EXEMPT_AUTHOR}, whose PR body is generated and cannot carry evidence")
        return 0
    found = problems(load_body())
    if not found:
        print("evidence check passed")
        return 0
    print("PR evidence check failed. Review reads verification results, so they must be in the PR:")
    for problem in found:
        print(f"  - {problem}")
    print("\nExample:\n\n## Evidence\n```\n$ npm test\nTest Files  42 passed (42)\n     Tests  318 passed (318)\n```")
    return 1


if __name__ == "__main__":
    sys.exit(main())
