import { createRequire } from "node:module";
import path from "node:path";
import { readFileSync } from "node:fs";

const consumer = createRequire(path.join(process.cwd(), "package.json"));

function load(name) {
  try {
    return consumer(name);
  } catch {
    process.stderr.write(
      `factory: the comment check needs the "${name}" package installed in this repository (npm ci) to parse its files.\n`,
    );
    process.exit(3);
  }
}

let tsModule;
const ts = () => (tsModule ??= load("typescript"));

const SCRIPT_KIND = { ts: "TS", tsx: "TSX", js: "JS", jsx: "JSX" };

function tsSource(text, kind) {
  const t = ts();
  const ext = kind === "tsx" ? "tsx" : kind === "jsx" ? "jsx" : kind;
  return t.createSourceFile(`file.${ext}`, text, t.ScriptTarget.Latest, true, t.ScriptKind[SCRIPT_KIND[kind]]);
}

function tsSpans(text, kind) {
  const t = ts();
  const sf = tsSource(text, kind);
  const found = new Map();
  const jsxText = [];
  const emptyJsx = [];
  const visit = (node) => {
    if (node.kind === t.SyntaxKind.JsxText) {
      jsxText.push([node.pos, node.end]);
      return;
    }
    if (node.kind === t.SyntaxKind.JsxExpression && !node.expression) {
      emptyJsx.push([node.getStart(sf), node.end]);
    }
    for (const r of t.getLeadingCommentRanges(text, node.pos) ?? []) found.set(r.pos, r.end);
    for (const r of t.getTrailingCommentRanges(text, node.end) ?? []) found.set(r.pos, r.end);
    for (const child of node.getChildren(sf)) visit(child);
  };
  visit(sf);
  const spans = [];
  for (const [start, end] of found) {
    if (start === 0 && text.startsWith("#!")) continue;
    if (jsxText.some(([a, b]) => start >= a && start < b)) continue;
    const wrapper = emptyJsx.find(([a, b]) => start >= a && end <= b);
    spans.push(wrapper ?? [start, end]);
  }
  return dedupe(spans);
}

function dedupe(spans) {
  const sorted = [...new Map(spans.map((s) => [`${s[0]}:${s[1]}`, s])).values()].sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const s of sorted) {
    const last = out[out.length - 1];
    if (last && s[0] < last[1]) last[1] = Math.max(last[1], s[1]);
    else out.push([...s]);
  }
  return out;
}

function cssSpans(text, offset) {
  const spans = [];
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === '"' || ch === "'") {
      i++;
      while (i < text.length && text[i] !== ch && text[i] !== "\n") i += text[i] === "\\" ? 2 : 1;
      i++;
    } else if (text.startsWith("/*", i)) {
      const end = text.indexOf("*/", i + 2);
      if (end === -1) throw new Error("unterminated CSS comment");
      spans.push([offset + i, offset + end + 2]);
      i = end + 2;
    } else i++;
  }
  return spans;
}

let svelteModule;
const svelte = () => (svelteModule ??= load("svelte/compiler"));

function svelteSpans(text) {
  const ast = svelte().parse(text, { modern: true });
  const spans = [];
  const walk = (node, inTemplate) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      for (const n of node) walk(n, inTemplate);
      return;
    }
    if (node.type === "Comment" && typeof node.start === "number") spans.push([node.start, node.end]);
    if (inTemplate && (node.type === "Line" || node.type === "Block") && typeof node.start === "number") {
      spans.push([node.start, node.end]);
    }
    for (const [key, value] of Object.entries(node)) {
      if (key === "parent") continue;
      walk(value, inTemplate);
    }
  };
  walk(ast.fragment, true);
  for (const script of [ast.instance, ast.module]) {
    if (!script) continue;
    const { start, end } = script.content;
    const lang = script.attributes?.find((a) => a.name === "lang");
    const isTs = Array.isArray(lang?.value) && lang.value.some((v) => v.data === "ts" || v.raw === "ts");
    for (const [a, b] of tsSpans(text.slice(start, end), isTs ? "ts" : "js")) spans.push([start + a, start + b]);
  }
  if (ast.css) spans.push(...cssSpans(text.slice(ast.css.content.start, ast.css.content.end), ast.css.content.start));
  return dedupe(spans);
}

function spansFor(kind, text) {
  return kind === "svelte" ? svelteSpans(text) : tsSpans(text, kind);
}

function printedWithoutComments(text, kind) {
  const t = ts();
  const sf = tsSource(text, kind);
  const printed = t.createPrinter({ removeComments: true }).printFile(sf);
  return printed.replace(/\{\s*\}/g, "{}").replace(/\s+/g, " ");
}

function strippedSvelte(text) {
  const ast = svelte().parse(text, { modern: true });
  const clean = (node) => {
    if (Array.isArray(node)) {
      return node
        .filter((n) => !(n && n.type === "Comment"))
        .filter((n) => !(n && n.type === "Text" && !n.data.trim()))
        .map(clean);
    }
    if (!node || typeof node !== "object") return node;
    const out = {};
    for (const [key, value] of Object.entries(node)) {
      if (["start", "end", "loc", "range", "leadingComments", "trailingComments", "comments", "parent"].includes(key)) continue;
      if (key === "content" && node.type === "Script") continue;
      if ((key === "data" || key === "raw") && node.type === "Text") {
        out[key] = value.replace(/\s+/g, " ").trim();
        continue;
      }
      if (node.type === "StyleSheet" && (key === "content" || key === "children")) continue;
      out[key] = clean(value);
    }
    return out;
  };
  const scripts = [ast.instance, ast.module]
    .filter(Boolean)
    .map((s) => {
      const lang = s.attributes?.find((a) => a.name === "lang");
      const isTs = Array.isArray(lang?.value) && lang.value.some((v) => v.data === "ts" || v.raw === "ts");
      return printedWithoutComments(text.slice(s.content.start, s.content.end), isTs ? "ts" : "js");
    });
  const css = ast.css ? text.slice(ast.css.content.start, ast.css.content.end) : "";
  const cssStripped = css.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\s+/g, " ").trim();
  return JSON.stringify({ fragment: clean(ast.fragment), scripts, css: cssStripped, options: clean(ast.options ?? null) });
}

function equivalent(kind, before, after) {
  try {
    if (kind === "svelte") return strippedSvelte(before) === strippedSvelte(after);
    return printedWithoutComments(before, kind) === printedWithoutComments(after, kind);
  } catch {
    return false;
  }
}

const mode = process.argv[2];
const input = JSON.parse(readFileSync(0, "utf8"));
const output = {};
for (const item of input) {
  try {
    output[item.id] = mode === "same" ? equivalent(item.kind, item.before, item.after) : spansFor(item.kind, item.text);
  } catch (error) {
    output[item.id] = { error: String(error?.message ?? error) };
  }
}
process.stdout.write(JSON.stringify(output));
