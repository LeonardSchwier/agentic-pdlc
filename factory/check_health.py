#!/usr/bin/env python3
import argparse
import ast
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from repo_files import ignore_patterns, is_ignored, source_files, tracked_files

BASELINE = os.path.join(".factory", "health-baseline.json")
MAX_FILE_LINES = 500
MAX_FUNCTION_LINES = 80
LARGE_BYTES = 1_000_000
SIZED_LANGS = {"python", "rust", "kotlin", "shell", "ts", "tsx", "js", "jsx", "svelte"}
CATEGORIES = ("file_lines", "function_lines", "markers", "unpinned", "large_files")
MARKER = re.compile(r"\b(" + "|".join(["TO" + "DO", "FIX" + "ME", "X" * 3]) + r")\b")
LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb")
EXACT_VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+][\w.]+)?")
NON_REGISTRY = ("file:", "workspace:", "link:", "git+", "github:", "http:", "https:")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*[\"']?([^\s\"'#]+)")
PINNED_REF = re.compile(r"@[0-9a-f]{40}$")
LATEST = re.compile(r"^\s*(?:-\s*)?(?:image|uses):\s*\S+:latest\b")
PIP_INSTALL = re.compile(r"pip3?\s+install\s+([^&;|]*)")
DOUBLE_QUOTED = r"\"(?:\\.|[^\"\\])*\""
STRINGS = {
    "rust": re.compile(DOUBLE_QUOTED + r"|'(?:\\.|[^'\\])'"),
    "default": re.compile(DOUBLE_QUOTED + r"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`"),
}
JS_FUNCTION = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)"
    r"|^\s*(?:export\s+)?(?:const|let)\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|\w+\s*=>)"
)
FUNCTION_START = {
    "rust": re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:async|const|unsafe|extern(?:\s+\"[^\"]*\")?)\s+)*fn\s+(\w+)"),
    "kotlin": re.compile(r"^\s*(?:[a-z]+\s+)*fun\s+(?:<[^>]+>\s*)?(?:[\w.<>?]+\.)?(\w+)\s*\("),
}
SHELL_FUNCTION = re.compile(r"^(?:function\s+)?([A-Za-z_][\w:-]*)\s*\(\)\s*\{")
JS_LANGS = {"ts", "tsx", "js", "jsx", "svelte"}
KOTLIN_EXPRESSION = re.compile(r"\)\s*(?::[^=]+)?=")


def read(root, path):
    try:
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            return fh.read()
    except (UnicodeDecodeError, OSError):
        return None


def brace_end(lines, start, strings):
    depth = 0
    opened = False
    for index in range(start, len(lines)):
        stripped = strings.sub("", lines[index])
        for ch in stripped:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth == 0:
                    return index
        if not opened and stripped.rstrip().endswith(";"):
            return None
    return None


def python_functions(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    return [
        (node.name, node.end_lineno - node.lineno + 1)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def shell_functions(lines):
    found = []
    for index, line in enumerate(lines):
        match = SHELL_FUNCTION.match(line)
        if not match:
            continue
        for end in range(index + 1, len(lines)):
            if lines[end] == "}":
                found.append((match.group(1), end - index + 1))
                break
    return found


def function_name(lang, line):
    if lang in JS_LANGS:
        match = JS_FUNCTION.match(line)
        return (match.group(1) or match.group(2)) if match else None
    match = FUNCTION_START[lang].match(line)
    return match.group(1) if match else None


def has_expression_body(lang, line):
    if "{" in line:
        return False
    if lang == "kotlin":
        return bool(KOTLIN_EXPRESSION.search(line))
    if lang in JS_LANGS:
        return bool(line.partition("=>")[2].strip())
    return False


def functions(lang, text):
    if lang == "python":
        return python_functions(text)
    lines = text.splitlines()
    if lang == "shell":
        return shell_functions(lines)
    strings = STRINGS.get(lang, STRINGS["default"])
    found = []
    for index, line in enumerate(lines):
        name = function_name(lang, line)
        if not name or has_expression_body(lang, strings.sub("", line)):
            continue
        end = brace_end(lines, index, strings)
        if end is not None:
            found.append((name, end - index + 1))
    return found


def measure_sizes(sources):
    file_lines = {}
    function_lines = {}
    for path, lang, text in sources:
        count = len(text.splitlines())
        if count > MAX_FILE_LINES:
            file_lines[path] = count
        seen = {}
        for name, length in functions(lang, text):
            seen[name] = seen.get(name, 0) + 1
            if length > MAX_FUNCTION_LINES:
                key = f"{path}::{name}" if seen[name] == 1 else f"{path}::{name}#{seen[name]}"
                function_lines[key] = length
    return file_lines, function_lines


def measure_markers(sources):
    result = {}
    for path, _, text in sources:
        count = sum(1 for line in text.splitlines() if MARKER.search(line))
        if count:
            result[path] = count
    return result


def logical_lines(text):
    joined = []
    buffer = ""
    for line in text.splitlines():
        if line.rstrip().endswith("\\"):
            buffer += line.rstrip()[:-1] + " "
        else:
            joined.append(buffer + line)
            buffer = ""
    if buffer:
        joined.append(buffer)
    return joined


def unpinned_packages(path, text, files):
    folder = os.path.dirname(path)
    if any(os.path.join(folder, name) in files for name in LOCKFILES):
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    found = []
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, spec in (data.get(section) or {}).items():
            if not EXACT_VERSION.fullmatch(str(spec)) and not str(spec).startswith(NON_REGISTRY):
                found.append(f"{path}:{name}@{spec} has no exact version and no lockfile pins it")
    return found


def unpinned_container(path, text):
    found = []
    for line in logical_lines(text):
        stripped = line.strip()
        upper = stripped.upper()
        if upper.startswith("FROM ") and len(stripped.split()) > 1:
            image = stripped.split()[1]
            tagged = ":" in image.split("/")[-1] and not image.endswith(":latest")
            if image != "scratch" and not image.startswith("$") and "@sha256:" not in image and not tagged:
                found.append(f"{path}:image {image} has no tag or digest")
        if upper.startswith("RUN "):
            for match in PIP_INSTALL.finditer(stripped):
                for token in match.group(1).split():
                    if not token.startswith(("-", ".", "/", "$")) and "==" not in token:
                        found.append(f"{path}:pip {token} has no ==version")
    return found


def unpinned_workflow(path, text):
    found = []
    for line in text.splitlines():
        match = USES.match(line)
        if match:
            target = match.group(1)
            local = target.startswith(("./", "docker://"))
            if not local and "@" in target and not PINNED_REF.search(target):
                found.append(f"{path}:action {target} is not pinned to a commit SHA")
        if LATEST.match(line):
            found.append(f"{path}:{line.strip().split()[-1]} uses the latest tag")
    return found


def is_workflow(path):
    in_github = path.startswith((".github/workflows/", ".github/actions/"))
    return path.endswith((".yml", ".yaml")) and (in_github or os.path.basename(path) in ("action.yml", "action.yaml"))


def is_container_file(name):
    return name == "Dockerfile" or name.startswith(("Containerfile", "Dockerfile.")) or name.endswith(".Containerfile")


def measure_unpinned(root, files):
    result = {}
    tracked = set(files)
    for path in files:
        name = os.path.basename(path)
        if name != "package.json" and not is_container_file(name) and not is_workflow(path):
            continue
        text = read(root, path)
        if text is None:
            continue
        if name == "package.json":
            found = unpinned_packages(path, text, tracked)
        elif is_workflow(path):
            found = unpinned_workflow(path, text)
        else:
            found = unpinned_container(path, text)
        for key in found:
            result[key] = 1
    return result


def measure_large(root, files):
    result = {}
    for path in files:
        full = os.path.join(root, path)
        if os.path.isfile(full) and not os.path.islink(full) and os.path.getsize(full) > LARGE_BYTES:
            result[path] = os.path.getsize(full)
    return result


def measure(root):
    patterns = ignore_patterns(root)
    files = [path for path in tracked_files(root) if not is_ignored(path, patterns)]
    sources = []
    for path, lang in source_files(root):
        if lang in SIZED_LANGS:
            text = read(root, path)
            if text is not None:
                sources.append((path, lang, text))
    file_lines, function_lines = measure_sizes(sources)
    return {
        "file_lines": file_lines,
        "function_lines": function_lines,
        "markers": measure_markers(sources),
        "unpinned": measure_unpinned(root, files),
        "large_files": measure_large(root, files),
    }


def load_baseline(root):
    path = os.path.join(root, BASELINE)
    if not os.path.exists(path):
        return {category: {} for category in CATEGORIES}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {category: data.get(category, {}) for category in CATEGORIES}


def write_baseline(root, current):
    os.makedirs(os.path.join(root, ".factory"), exist_ok=True)
    with open(os.path.join(root, BASELINE), "w", encoding="utf-8") as fh:
        json.dump({category: dict(sorted(current[category].items())) for category in CATEGORIES}, fh, indent=2)
        fh.write("\n")


FIXES = {
    "file_lines": f"A file over {MAX_FILE_LINES} lines does several jobs. Split it by responsibility.",
    "function_lines": f"A function over {MAX_FUNCTION_LINES} lines hides its steps. Extract the steps into named functions.",
    "markers": "A task marker is work that was not done. Do it now or record it as a roadmap item and delete the marker.",
    "unpinned": "An input that is not pinned changes under you. Pin the exact version, digest or commit SHA.",
    "large_files": "A tracked file over 1 MB bloats every clone. Generate it in the build or store it outside git.",
}


def compare(current, baseline):
    new = {}
    stale = 0
    for category in CATEGORIES:
        found, allowed = current[category], baseline[category]
        for key, value in found.items():
            if key not in allowed:
                new.setdefault(category, []).append(f"{key} ({value})" if category != "unpinned" else key)
            elif value > allowed[key]:
                new.setdefault(category, []).append(f"{key} grew from {allowed[key]} to {value}")
            elif value < allowed[key]:
                stale += 1
        stale += sum(1 for key in allowed if key not in found)
    return new, stale


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Code health: file and function size, task markers, unpinned inputs and large tracked files."
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--write-baseline", action="store_true", help="record today's findings as the shrink-only baseline")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    current = measure(root)
    if args.write_baseline:
        write_baseline(root, current)
        print(f"baseline written to {BASELINE}")
        return 0
    baseline = load_baseline(root)
    new, stale = compare(current, baseline)
    for category in CATEGORIES:
        print(f"{category}: {len(current[category])} found, {len(new.get(category, []))} new")
    if stale:
        print(f"{stale} baseline entries improved. Run check_health.py --write-baseline and commit {BASELINE}.")
    if not new:
        print("health check passed")
        return 0
    for category, items in new.items():
        print(f"\n{category}:")
        for item in items:
            print(f"  {item}")
        print(f"  {FIXES[category]}")
    print(f"\nhealth check failed. Fix the code; do not add entries to {BASELINE}.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
