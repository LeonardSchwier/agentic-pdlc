#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from comment_lexers import (
    LexError,
    clike_spans,
    html_regions,
    python_equivalent,
    python_spans,
    shell_spans,
)
from repo_files import source_files

JS_KINDS = {"ts", "tsx", "js", "jsx", "svelte"}
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "comments_js.mjs")

MESSAGE = (
    "Comments are banned in this codebase. Make the code say it instead: a precise name, "
    "a smaller function, a type, or a test. A rule an agent must follow belongs in a lint rule or check, "
    "and a tool suppression belongs in the tool's config file, never inline."
)


DIRECTIVE = re.compile(
    r"(@(vitest|jest)-environment|@vite-ignore|webpack[A-Z]\w*:|[#@]__(PURE|NO_SIDE_EFFECTS)__|<reference\b|<amd-"
    r"|@ts-(ignore|expect-error|nocheck|check)\b|eslint-(disable|enable)|(?-i:eslint\s|globals?\s|exported\s)"
    r"|prettier-ignore|svelte-ignore|istanbul ignore|c8 ignore|v8 ignore|@jsx|@flow\b|@license|@preserve"
    r"|[#@] sourceMappingURL|noqa|type:\s*ignore|pyright:|mypy:|pragma:|fmt:\s*(off|on|skip)|isort:|ruff:"
    r"|-\*-.*coding|shellcheck\s|ktlint-disable|@formatter:|noinspection|NOSONAR|#?region\b|#?endregion\b"
    r"|biome-ignore|deno-|nosemgrep|nosec\b|NOLINT|pylint:|@phpstan-|phpcs:|rubocop:|@SuppressWarnings)",
    re.IGNORECASE,
)


def is_directive(comment):
    body = comment[4:] if comment.startswith("<!--") else comment
    body = re.sub(r"^[\s/*#!]+", "", body)
    match = DIRECTIVE.match(body)
    if not match:
        return False
    if re.match(r"(eslint|globals?|exported)\s", match.group(0)):
        return comment.startswith("/*")
    return True


def utf16_to_index(text):
    if all(ord(c) < 0x10000 for c in text):
        return lambda k: k
    table = []
    for i, ch in enumerate(text):
        table.append(i)
        if ord(ch) >= 0x10000:
            table.append(i)
    table.append(len(text))
    return lambda k: table[k] if k < len(table) else len(text)


def run_helper(mode, items, root):
    if not items:
        return {}
    proc = subprocess.run(
        ["node", HELPER, mode],
        input=json.dumps(items),
        capture_output=True,
        text=True,
        cwd=root,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode or 2)
    return json.loads(proc.stdout)


def drop_shebang(text, spans):
    if text.startswith("#!"):
        return [s for s in spans if s[0] != 0]
    return spans


def collect(root, files):
    results = {}
    js_items = []
    for path, lang in files:
        with open(os.path.join(root, path), encoding="utf-8", errors="surrogateescape", newline="") as fh:
            text = fh.read()
        entry = {"lang": lang, "text": text, "spans": [], "replacements": {}, "error": None}
        results[path] = entry
        try:
            if lang == "python":
                entry["spans"], entry["replacements"] = python_spans(text)
            elif lang in ("rust", "kotlin", "css"):
                entry["spans"] = clike_spans(text, lang)
            elif lang == "shell":
                entry["spans"] = shell_spans(text)
            elif lang == "html":
                spans, scripts = html_regions(text)
                entry["spans"] = spans
                for n, (a, b) in enumerate(scripts):
                    js_items.append({"id": f"{path}\0{n}\0{a}", "kind": "js", "text": text[a:b]})
            elif lang in JS_KINDS:
                js_items.append({"id": f"{path}\0-\0-", "kind": lang, "text": text})
        except LexError as exc:
            entry["error"] = str(exc)
    for item_id, spans in run_helper("spans", js_items, root).items():
        path, _, offset = item_id.split("\0")
        entry = results[path]
        if isinstance(spans, dict):
            entry["error"] = spans["error"]
            continue
        base = 0 if offset == "-" else int(offset)
        region = entry["text"] if offset == "-" else next(i["text"] for i in js_items if i["id"] == item_id)
        conv = utf16_to_index(region)
        entry["spans"].extend((base + conv(a), base + conv(b)) for a, b in spans)
    for entry in results.values():
        entry["spans"] = sorted(set(drop_shebang(entry["text"], entry["spans"])))
    return results


def remove_spans(text, spans, replacements):
    removed = bytearray(len(text))
    inserts = {}
    for start, end in spans:
        for k in range(start, end):
            removed[k] = 1
        if (start, end) in replacements:
            inserts[start] = replacements[(start, end)]
    out_lines = []
    pos = 0
    dropped_any = False
    lines = text.splitlines(keepends=True)
    for line in lines:
        start, end = pos, pos + len(line)
        pos = end
        body_end = end - (len(line) - len(line.rstrip("\r\n")))
        touched = any(removed[start:end]) or any(start <= k < end for k in inserts)
        if not touched:
            out_lines.append((line, False))
            continue
        chars = []
        k = start
        while k < body_end:
            if k in inserts:
                chars.append(inserts[k])
            if not removed[k]:
                chars.append(text[k])
            elif chars and chars[-1] == " " and k + 1 < body_end and not removed[k + 1] and text[k + 1] == " ":
                while k + 1 < body_end and text[k + 1] == " ":
                    k += 1
            k += 1
        newline = line[len(line.rstrip("\r\n")):]
        content = "".join(chars).rstrip()
        if not content.strip():
            out_lines.append((None, True))
            dropped_any = True
            continue
        out_lines.append((content + newline, False))
    result = []
    previous_dropped = False
    for line, dropped in out_lines:
        if dropped:
            previous_dropped = True
            continue
        if previous_dropped and not line.strip() and (not result or not result[-1].strip()):
            previous_dropped = False
            continue
        previous_dropped = False
        result.append(line)
    if dropped_any:
        head = []
        if result and result[0].startswith("#!"):
            head.append(result.pop(0))
        while result and not result[0].strip():
            result.pop(0)
        while result and not result[-1].strip():
            result.pop()
        result = head + result
    new_text = "".join(result)
    if text.endswith("\n") and new_text and not new_text.endswith("\n"):
        new_text += "\n"
    return new_text


def strip_ws(text):
    return "".join(text.split())


def verify(root, path, entry, new_text):
    lang = entry["lang"]
    if lang == "python":
        return python_equivalent(entry["text"], new_text), None
    if lang in JS_KINDS:
        return None, {"id": path, "kind": lang, "before": entry["text"], "after": new_text}
    expected = []
    last = 0
    for start, end in entry["spans"]:
        expected.append(entry["text"][last:start])
        last = end
    expected.append(entry["text"][last:])
    if strip_ws("".join(expected)) != strip_ws(new_text):
        return False, None
    try:
        if lang in ("rust", "kotlin", "css"):
            again = clike_spans(new_text, lang)
        elif lang == "shell":
            again = drop_shebang(new_text, shell_spans(new_text))
        else:
            again, _ = html_regions(new_text)
    except LexError:
        return False, None
    return all(is_directive(new_text[a:b]) for a, b in again), None


def line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fail on any comment in source code; --fix removes them.")
    parser.add_argument("paths", nargs="*", help="limit to these tracked files")
    parser.add_argument("--root", default=".")
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    results = collect(root, source_files(root, args.paths or None))
    errors = {p: e["error"] for p, e in results.items() if e["error"]}
    for path, err in sorted(errors.items()):
        print(f"{path}: could not parse: {err}")
    offenders = {p: e for p, e in results.items() if e["spans"] and not e["error"]}
    if not args.fix:
        total = 0
        for path in sorted(offenders):
            entry = offenders[path]
            for start, end in entry["spans"]:
                total += 1
                snippet = " ".join(entry["text"][start:end].split())[:80]
                print(f"{path}:{line_of(entry['text'], start)}: comment: {snippet}")
        if total:
            print(f"\n{total} comment(s) in {len(offenders)} file(s). {MESSAGE}")
            print("Run `python3 <factory>/check_comments.py --fix` to delete them, then review the diff.")
        return 1 if total or errors else 0
    directives = []
    for path, entry in offenders.items():
        kept = []
        for start, end in entry["spans"]:
            if is_directive(entry["text"][start:end]):
                directives.append(f"{path}:{line_of(entry['text'], start)}: {' '.join(entry['text'][start:end].split())[:100]}")
            else:
                kept.append((start, end))
        entry["spans"] = kept
    offenders = {p: e for p, e in offenders.items() if e["spans"]}
    pending = {}
    js_checks = []
    for path, entry in offenders.items():
        new_text = remove_spans(entry["text"], entry["spans"], entry["replacements"])
        ok, js_item = verify(root, path, entry, new_text)
        pending[path] = new_text
        if js_item:
            js_checks.append(js_item)
        elif not ok:
            errors[path] = "removal would change the code"
            del pending[path]
    for path, same in run_helper("same", js_checks, root).items():
        if same is not True:
            errors[path] = "removal would change the code"
            pending.pop(path, None)
    for path, new_text in pending.items():
        with open(os.path.join(root, path), "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(new_text)
    for path in sorted(p for p in errors if p in offenders):
        print(f"{path}: not changed: {errors[path]}")
    print(f"removed comments from {len(pending)} file(s)")
    if directives:
        print(f"\n{len(directives)} tool directive comment(s) left in place. They change behavior, so move each into the tool's config by hand:")
        for line in directives:
            print(f"  {line}")
    return 1 if errors or directives else 0


if __name__ == "__main__":
    sys.exit(main())
