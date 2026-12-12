#!/usr/bin/env python3
import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys

LABEL = "failure-pattern"


def gh(*args, input_text=None):
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, input=input_text)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])}: {proc.stderr.strip()}")
    return proc.stdout


def gh_json(*args):
    return json.loads(gh(*args) or "null")


def failed_runs(repo, since):
    runs = []
    page = 1
    while True:
        data = gh_json(
            "api", f"repos/{repo}/actions/runs?status=failure&per_page=100&page={page}&created=>={since}"
        )
        batch = data.get("workflow_runs", [])
        runs.extend(batch)
        if len(batch) < 100:
            return runs
        page += 1


def patterns(repo, since, ignore_workflows):
    groups = {}
    for run in failed_runs(repo, since):
        if run["name"] in ignore_workflows or run.get("event") == "schedule" and run["name"] == "Failure patterns":
            continue
        actor = (run.get("actor") or {}).get("login", "")
        if actor.endswith("[bot]") and actor != "github-actions[bot]":
            continue
        source = f"pr:{run['pull_requests'][0]['number']}" if run.get("pull_requests") else f"branch:{run['head_branch']}"
        jobs = gh_json("api", f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100").get("jobs", [])
        for job in jobs:
            if job.get("conclusion") != "failure":
                continue
            steps = [s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"] or ["(job)"]
            for step in steps:
                key = f"{run['name']} / {job['name']} / {step}"
                group = groups.setdefault(key, {"sources": set(), "examples": []})
                group["sources"].add(source)
                if len(group["examples"]) < 5:
                    group["examples"].append(job["html_url"])
    return groups


def item_key(key):
    return hashlib.sha1(key.encode()).hexdigest()[:10]


def item_text(key, group, days):
    title = f"Turn the recurring failure in \"{key}\" into a check"
    examples = "\n".join(f"- {url}" for url in group["examples"])
    body = (
        f"`{key}` failed in {len(group['sources'])} different pull requests or branches in the last {days} days.\n\n"
        "A check that keeps failing means agents keep making the same mistake. Read the failed runs below, "
        "name the mistake, and remove it at the root, in this order of preference: change the design so the "
        "mistake cannot be written, add a lint rule or check with a message that names the fix, add a test. "
        "Then clean up every existing instance of the pattern, not only new ones.\n\n"
        f"Failed runs:\n{examples}\n\nfactory-key: {item_key(key)}"
    )
    return title, body


def existing_keys(repo, roadmap):
    keys = set()
    if roadmap and os.path.exists(roadmap):
        with open(roadmap, encoding="utf-8") as fh:
            text = fh.read()
        keys.update(part.split()[0] for part in text.split("factory-key: ")[1:] if part.split())
    issues = gh_json("issue", "list", "-R", repo, "--label", LABEL, "--state", "all", "--limit", "500", "--json", "body")
    for issue in issues or []:
        for part in (issue.get("body") or "").split("factory-key: ")[1:]:
            if part.split():
                keys.add(part.split()[0])
    return keys


def add_to_roadmap(path, title, body, section="Open"):
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    detail = " ".join(body.split())
    item = f"- [ ] **{title}.** {detail}"
    heading = f"## {section}".lower()
    open_at = next((i for i, line in enumerate(lines) if line.strip().lower().startswith(heading)), None)
    if open_at is None:
        raise SystemExit(f"{path} has no '## {section}' section; pass --roadmap-section with the heading that holds open items")
    else:
        end = next((i for i in range(open_at + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        while end > open_at + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, item)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def file_issue(repo, title, body):
    gh("label", "create", LABEL, "-R", repo, "--color", "B60205", "--description", "Recurring CI failure to turn into a check", "--force")
    return gh("issue", "create", "-R", repo, "--title", title, "--label", LABEL, "--body-file", "-", input_text=body).strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Turn CI failures that recur across PRs into ROADMAP.md items or issues.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--min-sources", type=int, default=3)
    parser.add_argument("--roadmap", default="ROADMAP.md")
    parser.add_argument("--roadmap-section", default="Open", help="the ## heading whose list holds open items")
    parser.add_argument("--roadmap-command", default="", help="command that adds an item; gets FACTORY_ITEM_TITLE and FACTORY_ITEM_BODY")
    parser.add_argument("--ignore-workflow", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    since = (datetime.date.today() - datetime.timedelta(days=args.days)).isoformat()
    groups = patterns(args.repo, since, set(args.ignore_workflow))
    recurring = {k: g for k, g in groups.items() if len(g["sources"]) >= args.min_sources}
    known = existing_keys(args.repo, args.roadmap)
    use_roadmap = bool(args.roadmap_command) or os.path.exists(args.roadmap)
    new_items = []
    for key, group in sorted(recurring.items(), key=lambda kv: -len(kv[1]["sources"])):
        if item_key(key) in known:
            print(f"already tracked: {key}")
            continue
        title, body = item_text(key, group, args.days)
        new_items.append((title, body))
        print(f"recurring ({len(group['sources'])} sources): {key}")
    if args.dry_run or not new_items:
        print(f"{len(new_items)} new failure pattern(s)" + (" (dry run)" if args.dry_run else ""))
        return 0
    for title, body in new_items:
        if args.roadmap_command:
            env = dict(os.environ, FACTORY_ITEM_TITLE=title, FACTORY_ITEM_BODY=body)
            subprocess.run(args.roadmap_command, shell=True, check=True, env=env)
        elif use_roadmap:
            add_to_roadmap(args.roadmap, title, body, args.roadmap_section)
        else:
            print(file_issue(args.repo, title, body))
    if use_roadmap and not args.roadmap_command:
        print(f"appended {len(new_items)} item(s) to {args.roadmap}; the workflow opens a pull request for it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
