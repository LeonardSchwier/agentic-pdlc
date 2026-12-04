import fnmatch
import os
import subprocess

LANG_BY_EXT = {
    ".py": "python",
    ".rs": "rust",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".sh": "shell",
    ".bash": "shell",
    ".css": "css",
    ".html": "html",
    ".htm": "html",
    ".ts": "ts",
    ".mts": "ts",
    ".cts": "ts",
    ".tsx": "tsx",
    ".js": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".jsx": "jsx",
    ".svelte": "svelte",
}

SHEBANG_LANGS = (("python", "python"), ("node", "js"), ("bash", "shell"), ("/sh", "shell"), (" sh", "shell"))

IGNORE_FILE = os.path.join(".factory", "ignore")


def tracked_files(root):
    out = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def ignore_patterns(root):
    path = os.path.join(root, IGNORE_FILE)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [line.strip() for line in fh if line.strip()]


def is_ignored(path, patterns):
    for pattern in patterns:
        if pattern.endswith("/"):
            if path.startswith(pattern):
                return True
        elif fnmatch.fnmatchcase(path, pattern):
            return True
    return False


def language_of(root, path):
    ext = os.path.splitext(path)[1].lower()
    if ext in LANG_BY_EXT:
        return LANG_BY_EXT[ext]
    if ext:
        return None
    full = os.path.join(root, path)
    if os.path.islink(full) or not os.path.isfile(full):
        return None
    with open(full, "rb") as fh:
        first = fh.readline(200)
    if not first.startswith(b"#!"):
        return None
    line = first.decode("utf-8", "replace")
    for needle, lang in SHEBANG_LANGS:
        if needle in line:
            return lang
    return None


def source_files(root, paths=None):
    patterns = ignore_patterns(root)
    candidates = paths if paths else tracked_files(root)
    result = []
    for path in candidates:
        if is_ignored(path, patterns):
            continue
        full = os.path.join(root, path)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        lang = language_of(root, path)
        if lang:
            result.append((path, lang))
    return result
