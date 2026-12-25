#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from repo_files import ignore_patterns, is_ignored, tracked_files

BASELINE = os.path.join(".factory", "docs-baseline.json")
LINK = re.compile(r"(!?)\[[^\]]*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})\s*(.*)$")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
INLINE_CODE = re.compile(r"`[^`]*`")
SCRIPT_REF = re.compile(r"(?<![\w./<$-])((?:[\w.-]+/)+[\w.-]+\.(?:sh|py|mjs|js))\b")
OUTSIDE_PREFIXES = ("build/", "dist/", "node_modules/", "target/", "http", "www.")
SHELL_INFO = ("sh", "bash", "shell")


def read(root, path):
    try:
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            return fh.read()
    except (UnicodeDecodeError, OSError):
        return ""


def slug(heading):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().lower())
    text = re.sub(r"[`*_]|<[^>]+>", "", text)
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def split_blocks(text):
    prose = []
    blocks = []
    fence = None
    info = ""
    body = []
    start = 0
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE_OPEN.match(line)
        if fence is None:
            if match:
                fence, info, body, start = match.group(1)[0], match.group(2).strip(), [], number
            else:
                prose.append((number, line))
        elif match and match.group(1)[0] == fence and not match.group(2).strip():
            blocks.append((start, info, "\n".join(body)))
            fence = None
        else:
            body.append(line)
    return prose, blocks


def anchors(text):
    prose, _ = split_blocks(text)
    seen = {}
    result = set()
    for _, line in prose:
        match = HEADING.match(line)
        if match:
            base = slug(match.group(1))
            count = seen.get(base, 0)
            seen[base] = count + 1
            result.add(base if count == 0 else f"{base}-{count}")
    return result


def resolve(path, file_part):
    if not file_part:
        return path
    if file_part.startswith("/"):
        return file_part.lstrip("/")
    return os.path.normpath(os.path.join(os.path.dirname(path), file_part))


def check_links(root, files):
    problems = []
    cache = {}
    for path in files:
        prose, _ = split_blocks(read(root, path))
        for number, line in prose:
            for match in LINK.finditer(INLINE_CODE.sub("", line)):
                image, target = match.group(1), match.group(2).strip("<>")
                if SCHEME.match(target) or target.startswith("//"):
                    continue
                file_part, _, fragment = target.partition("#")
                resolved = resolve(path, file_part.split("?")[0])
                if resolved.startswith(".."):
                    continue
                if not os.path.exists(os.path.join(root, resolved)):
                    kind = "missing-image" if image else "broken-link"
                    problems.append((f"{kind}:{path}:{target}", f"{path}:{number}: {target} does not exist. Fix the path or remove the link."))
                elif fragment and resolved.endswith(".md"):
                    if resolved not in cache:
                        cache[resolved] = anchors(read(root, resolved))
                    if fragment.lower() not in cache[resolved]:
                        problems.append((f"broken-anchor:{path}:{target}", f"{path}:{number}: {resolved} has no heading for #{fragment}. Link to a heading that exists."))
    return problems


def check_commands(root, files):
    problems = []
    for path in files:
        if os.path.basename(path) != "README.md":
            continue
        prose, blocks = split_blocks(read(root, path))
        lines = [(n, line) for n, line in prose if "`" in line]
        lines += [(start, line) for start, _, body in blocks for line in body.splitlines()]
        seen = set()
        for number, line in lines:
            for match in SCRIPT_REF.finditer(line):
                ref = match.group(1)
                if ref.startswith(OUTSIDE_PREFIXES) or ref in seen:
                    continue
                seen.add(ref)
                candidates = (ref, os.path.normpath(os.path.join(os.path.dirname(path), ref)))
                found = next((c for c in candidates if os.path.isfile(os.path.join(root, c))), None)
                if found is None:
                    problems.append((f"missing-command:{path}:{ref}", f"{path}:{number}: {ref} is named but does not exist. Fix the name or add the script."))
                elif found.endswith(".sh") and not os.access(os.path.join(root, found), os.X_OK):
                    problems.append((f"not-executable:{path}:{ref}", f"{path}:{number}: {found} is not executable. Run chmod +x on it."))
    return problems


def check_runnable(root, files):
    problems = []
    for path in files:
        _, blocks = split_blocks(read(root, path))
        for index, (start, info, body) in enumerate(blocks, 1):
            words = info.split()
            if "runnable" not in words or words[0] not in SHELL_INFO:
                continue
            proc = subprocess.run(["bash", "-n"], input=body, capture_output=True, text=True)
            if proc.returncode != 0:
                problems.append((f"runnable-syntax:{path}:{index}", f"{path}:{start}: the runnable block has a syntax error: {proc.stderr.strip()}"))
    return problems


def collect(root):
    patterns = ignore_patterns(root)
    files = [
        path
        for path in tracked_files(root)
        if path.endswith(".md") and not is_ignored(path, patterns) and os.path.isfile(os.path.join(root, path))
    ]
    problems = check_links(root, files) + check_commands(root, files) + check_runnable(root, files)
    return files, dict(problems)


def load_baseline(root):
    path = os.path.join(root, BASELINE)
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as fh:
        return set(json.load(fh)["problems"])


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Docs check: relative links, images and anchors resolve, scripts named in a README exist, runnable blocks parse."
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--write-baseline", action="store_true", help="record today's problems as the shrink-only baseline")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    files, problems = collect(root)
    if args.write_baseline:
        os.makedirs(os.path.join(root, ".factory"), exist_ok=True)
        with open(os.path.join(root, BASELINE), "w", encoding="utf-8") as fh:
            json.dump({"problems": sorted(problems)}, fh, indent=2)
            fh.write("\n")
        print(f"baseline written to {BASELINE} with {len(problems)} entries")
        return 0
    baseline = load_baseline(root)
    new = {key: message for key, message in problems.items() if key not in baseline}
    fixed = baseline - set(problems)
    print(f"{len(files)} Markdown files, {len(problems) - len(new)} baselined problems, {len(new)} new")
    if fixed:
        print(f"{len(fixed)} baseline entries are fixed. Run check_docs.py --write-baseline and commit {BASELINE}.")
    if not new:
        print("docs check passed")
        return 0
    for message in new.values():
        print(f"  {message}")
    print("\ndocs check failed. A reader or an agent follows these links and commands, so they must be true.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
