import ast
import io
import re
import tokenize


class LexError(Exception):
    pass


def line_offsets(text):
    offsets = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            offsets.append(i + 1)
    return offsets


def python_spans(text):
    offsets = line_offsets(text)
    spans = []
    replacements = {}
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        raise LexError(str(exc)) from exc
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            start = offsets[tok.start[0] - 1] + tok.start[1]
            end = offsets[tok.end[0] - 1] + tok.end[1]
            spans.append((start, end))
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise LexError(str(exc)) from exc
    lines = text.splitlines(keepends=True)

    def char_offset(lineno, col_bytes):
        line = lines[lineno - 1]
        return offsets[lineno - 1] + len(line.encode("utf-8")[:col_bytes].decode("utf-8", "replace"))

    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            body = getattr(node, field, None)
            if not isinstance(body, list):
                continue
            for stmt in body:
                if not is_string_statement(stmt):
                    continue
                start = char_offset(stmt.lineno, stmt.col_offset)
                end = char_offset(stmt.end_lineno, stmt.end_col_offset)
                spans.append((start, end))
                if all(is_string_statement(s) for s in body) and stmt is body[0]:
                    replacements[(start, end)] = "pass"
    return spans, replacements


def is_string_statement(stmt):
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, (str, bytes))
    )


def python_equivalent(before, after):
    class Strip(ast.NodeTransformer):
        def generic_visit(self, node):
            super().generic_visit(node)
            for field in ("body", "orelse", "finalbody"):
                body = getattr(node, field, None)
                if isinstance(body, list) and body and all(isinstance(s, ast.stmt) for s in body):
                    kept = [s for s in body if not is_string_statement(s)]
                    if not kept and field == "body" and not isinstance(node, ast.Module):
                        kept = [ast.Pass()]
                    setattr(node, field, kept)
            return node

    try:
        a = Strip().visit(ast.parse(before))
        b = Strip().visit(ast.parse(after))
    except SyntaxError:
        return False
    return ast.dump(a, include_attributes=False) == ast.dump(b, include_attributes=False)


class CLikeLexer:
    def __init__(self, text, lang):
        self.text = text
        self.n = len(text)
        self.lang = lang
        self.spans = []
        self.nested = lang in ("rust", "kotlin")
        self.line_comments = lang in ("rust", "kotlin")

    def run(self):
        i = self.code(0, None)
        if i < self.n:
            raise LexError(f"unbalanced input at offset {i}")
        return self.spans

    def code(self, i, stop):
        t = self.text
        depth = 0
        while i < self.n:
            ch = t[i]
            if stop is not None:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    if depth == 0:
                        return i
                    depth -= 1
            if self.line_comments and t.startswith("//", i):
                end = t.find("\n", i)
                end = self.n if end == -1 else end
                self.spans.append((i, end))
                i = end
            elif t.startswith("/*", i):
                end = self.block_end(i)
                self.spans.append((i, end))
                i = end
            elif self.lang == "rust":
                i = self.rust_token(i)
            elif self.lang == "kotlin":
                i = self.kotlin_token(i)
            else:
                i = self.css_token(i)
        if stop is not None:
            raise LexError("unterminated template expression")
        return i

    def block_end(self, i):
        t = self.text
        depth = 0
        j = i
        while j < self.n:
            if t.startswith("/*", j):
                depth += 1 if (self.nested or depth == 0) else 0
                j += 2
            elif t.startswith("*/", j):
                depth -= 1
                j += 2
                if depth == 0:
                    return j
            else:
                j += 1
        raise LexError(f"unterminated block comment at offset {i}")

    def quoted(self, i, quote):
        t = self.text
        j = i + 1
        while j < self.n:
            if t[j] == "\\":
                j += 2
            elif t[j] == quote:
                return j + 1
            elif t[j] == "\n" and self.lang == "css":
                return j
            else:
                j += 1
        raise LexError(f"unterminated string at offset {i}")

    def css_token(self, i):
        ch = self.text[i]
        if ch in ("'", '"'):
            return self.quoted(i, ch)
        return i + 1

    def rust_token(self, i):
        t = self.text
        m = re.compile(r"b?r(#*)\"").match(t, i)
        if m and (i == 0 or not (t[i - 1].isalnum() or t[i - 1] == "_")):
            hashes = m.group(1)
            close = '"' + hashes
            end = t.find(close, m.end())
            if end == -1:
                raise LexError(f"unterminated raw string at offset {i}")
            return end + len(close)
        ch = t[i]
        if ch == '"':
            return self.quoted(i, '"')
        if ch == "b" and t.startswith("b'", i) and (i == 0 or not (t[i - 1].isalnum() or t[i - 1] == "_")):
            return self.quoted(i + 1, "'")
        if ch == "'":
            if t.startswith("\\", i + 1):
                return self.quoted(i, "'")
            if i + 2 < self.n and t[i + 2] == "'":
                return i + 3
            return i + 1
        return i + 1

    def kotlin_token(self, i):
        t = self.text
        if t.startswith('"""', i):
            return self.kotlin_string(i + 3, '"""')
        ch = t[i]
        if ch == '"':
            return self.kotlin_string(i + 1, '"')
        if ch == "'":
            return self.quoted(i, "'")
        return i + 1

    def kotlin_string(self, j, close):
        t = self.text
        while j < self.n:
            if close == '"' and t[j] == "\\":
                j += 2
            elif t.startswith("${", j):
                j = self.code(j + 2, "}") + 1
            elif t.startswith(close, j):
                if close == '"""':
                    while t.startswith('"', j + 3):
                        j += 1
                return j + len(close)
            else:
                j += 1
        raise LexError("unterminated string")


def clike_spans(text, lang):
    return CLikeLexer(text, lang).run()


SHELL_WORD_START = set(" \t\n;&|()<>")
HEREDOC_RE = re.compile(r"<<(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|\\?([A-Za-z_][A-Za-z0-9_]*))")


class ShellLexer:
    def __init__(self, text):
        self.text = text
        self.n = len(text)
        self.spans = []
        self.heredocs = []

    def run(self):
        i = self.code(0, False)
        if i < self.n:
            raise LexError(f"unbalanced input at offset {i}")
        return self.spans

    def code(self, i, in_subshell):
        t = self.text
        depth = 0
        while i < self.n:
            ch = t[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "\n":
                i += 1
                if self.heredocs:
                    i = self.skip_heredocs(i)
                continue
            if ch == "#" and (i == 0 or t[i - 1] in SHELL_WORD_START):
                end = t.find("\n", i)
                end = self.n if end == -1 else end
                self.spans.append((i, end))
                i = end
                continue
            if ch == "'":
                end = t.find("'", i + 1)
                if end == -1:
                    raise LexError(f"unterminated single quote at offset {i}")
                i = end + 1
                continue
            if ch == "$" and t.startswith("$'", i):
                i = self.ansi_c(i + 2)
                continue
            if ch == '"':
                i = self.double(i + 1)
                continue
            if ch == "`":
                i = self.backtick(i + 1)
                continue
            if t.startswith("$(", i):
                i = self.code(i + 2, True) + 1
                continue
            if t.startswith("<<<", i):
                i += 3
                continue
            if t.startswith("<<", i):
                m = HEREDOC_RE.match(t, i)
                if m:
                    delim = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
                    self.heredocs.append((delim, m.group(1) == "-"))
                    i = m.end()
                    continue
            if in_subshell:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    if depth == 0:
                        return i
                    depth -= 1
            i += 1
        if in_subshell:
            raise LexError("unterminated command substitution")
        return i

    def skip_heredocs(self, i):
        t = self.text
        while self.heredocs:
            delim, strip_tabs = self.heredocs.pop(0)
            while True:
                if i >= self.n:
                    raise LexError(f"unterminated heredoc {delim}")
                end = t.find("\n", i)
                end = self.n if end == -1 else end
                line = t[i:end]
                if strip_tabs:
                    line = line.lstrip("\t")
                i = end + 1 if end < self.n else self.n
                if line == delim:
                    break
        return i

    def double(self, j):
        t = self.text
        while j < self.n:
            ch = t[j]
            if ch == "\\":
                j += 2
            elif ch == '"':
                return j + 1
            elif t.startswith("$(", j):
                j = self.code(j + 2, True) + 1
            elif ch == "`":
                j = self.backtick(j + 1)
            else:
                j += 1
        raise LexError("unterminated double quote")

    def ansi_c(self, j):
        t = self.text
        while j < self.n:
            if t[j] == "\\":
                j += 2
            elif t[j] == "'":
                return j + 1
            else:
                j += 1
        raise LexError("unterminated $'' string")

    def backtick(self, j):
        t = self.text
        while j < self.n:
            if t[j] == "\\":
                j += 2
            elif t[j] == "`":
                return j + 1
            else:
                j += 1
        raise LexError("unterminated backtick")


def shell_spans(text):
    return ShellLexer(text).run()


HTML_BLOCK_RE = re.compile(r"<(script|style)\b[^>]*>(.*?)</\1\s*>", re.IGNORECASE | re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def html_regions(text):
    spans = []
    scripts = []
    blocked = []
    for m in HTML_BLOCK_RE.finditer(text):
        start, end = m.start(2), m.end(2)
        blocked.append((m.start(), m.end()))
        if m.group(1).lower() == "style":
            spans.extend((start + a, start + b) for a, b in clike_spans(m.group(2), "css"))
        else:
            tag = text[m.start():m.start(2)]
            if re.search(r"type\s*=\s*[\"']?(application/(ld\+)?json|importmap)", tag, re.IGNORECASE):
                continue
            scripts.append((start, end))
    for m in HTML_COMMENT_RE.finditer(text):
        if not any(a <= m.start() < b for a, b in blocked):
            spans.append((m.start(), m.end()))
    return spans, scripts
