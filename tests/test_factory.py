import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FACTORY = os.path.join(ROOT, "factory")
sys.path.insert(0, FACTORY)

import check_comments
import check_pr_evidence
import failure_patterns
from comment_lexers import clike_spans, python_equivalent, python_spans, shell_spans

def comments(text, spans):
    return [text[a:b] for a, b in spans]


class LexerTest(unittest.TestCase):
    def test_python_comments_and_docstrings(self):
        src = textwrap.dedent(
            '''\
            #!/usr/bin/env python3
            """Module doc."""
            x = "# not a comment"  # trailing


            def f():
                """Only a docstring."""


            class C:
                """Doc."""

                y = 1
            '''
        )
        spans, replacements = python_spans(src)
        found = comments(src, check_comments.drop_shebang(src, spans))
        self.assertIn("# trailing", found)
        self.assertIn('"""Module doc."""', found)
        self.assertNotIn('"# not a comment"', found)
        new = check_comments.remove_spans(src, check_comments.drop_shebang(src, spans), replacements)
        self.assertTrue(new.startswith("#!/usr/bin/env python3\nx ="))
        self.assertIn("def f():\n    pass\n", new)
        self.assertNotIn('"""', new)
        self.assertTrue(python_equivalent(src, new))

    def test_rust_strings_lifetimes_and_nested_blocks(self):
        src = 'fn a<\'a>(s: &\'a str) -> char { let u = "http://x"; let r = r#"/* no */"#; /* outer /* inner */ still */ \'/\' } // end\n'
        found = comments(src, clike_spans(src, "rust"))
        self.assertEqual(found, ["/* outer /* inner */ still */", "// end"])

    def test_kotlin_templates_and_raw_strings(self):
        src = 'val a = "${b.map { "//x" }}" // c\nval r = """/* raw */"""\n/* d */\n'
        found = comments(src, clike_spans(src, "kotlin"))
        self.assertEqual(found, ["// c", "/* d */"])

    def test_css_has_no_line_comments(self):
        src = 'a { background: url(http://x/y.png); content: "/* no */"; } /* yes */\n'
        self.assertEqual(comments(src, clike_spans(src, "css")), ["/* yes */"])

    def test_shell_quotes_heredocs_and_special_hash(self):
        src = textwrap.dedent(
            """\
            #!/bin/sh
            echo "# no" '# no' $# ${#x} a#b # yes
            cat <<EOF
            # inside heredoc
            EOF
            read -r a <<<"$x" # also yes
            v=$(echo "x" # inner
            )
            """
        )
        found = comments(src, check_comments.drop_shebang(src, shell_spans(src)))
        self.assertEqual(found, ["# yes", "# also yes", "# inner"])


class RemovalTest(unittest.TestCase):
    def test_whole_lines_go_and_blank_runs_collapse(self):
        src = "a = 1\n\n# one\n# two\n\nb = 2  # tail\n"
        spans, repl = python_spans(src)
        self.assertEqual(check_comments.remove_spans(src, spans, repl), "a = 1\n\nb = 2\n")

    def test_directives_are_recognised(self):
        self.assertTrue(check_comments.is_directive("// @vitest-environment jsdom"))
        self.assertTrue(check_comments.is_directive("# noqa: E402"))
        self.assertTrue(check_comments.is_directive("/* global document */"))
        self.assertTrue(check_comments.is_directive("// nosemgrep: rule.id -- reason"))
        self.assertTrue(check_comments.is_directive("# nosec B101"))
        self.assertFalse(check_comments.is_directive("/// global settings live here"))
        self.assertFalse(check_comments.is_directive("// exported so a test can reach it"))
        self.assertTrue(check_comments.is_directive("/* exported helper */"))
        self.assertFalse(check_comments.is_directive("/** Global state */"))
        self.assertFalse(check_comments.is_directive("// explains why"))


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", self.dir], check=True)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, path, text):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        subprocess.run(["git", "-C", self.dir, "add", path], check=True)

    def run_tool(self, name, *args):
        return subprocess.run(
            [sys.executable, os.path.join(FACTORY, name), "--root", self.dir, *args],
            capture_output=True,
            text=True,
            cwd=self.dir,
        )

    def test_comment_check_fails_then_fix_cleans(self):
        self.write("app.py", "x = 1  # why\n")
        self.write("run.sh", "#!/bin/sh\n# say hi\necho hi\n")
        self.write(".factory/ignore", "vendor/\n")
        self.write("vendor/lib.py", "# third party\n")
        self.assertEqual(self.run_tool("check_comments.py").returncode, 1)
        self.assertEqual(self.run_tool("check_comments.py", "--fix").returncode, 0)
        self.assertEqual(self.run_tool("check_comments.py").returncode, 0)
        with open(os.path.join(self.dir, "run.sh")) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\necho hi\n")

    def test_fix_keeps_directives_and_fails(self):
        self.write("a.py", "import os  # noqa: F401\n")
        result = self.run_tool("check_comments.py", "--fix")
        self.assertEqual(result.returncode, 1)
        self.assertIn("noqa", result.stdout)

    def test_fix_removes_prose_next_to_a_kept_directive_in_shell(self):
        self.write("run.sh", "#!/bin/sh\n# shellcheck disable=SC2034\nA=1\n# explain\necho hi\n")
        result = self.run_tool("check_comments.py", "--fix")
        self.assertIn("shellcheck", result.stdout)
        with open(os.path.join(self.dir, "run.sh")) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\n# shellcheck disable=SC2034\nA=1\necho hi\n")

    def test_escape_hatch_baseline_only_shrinks(self):
        skip = "@pytest." + "mark.skip\ndef test_a():\n    pass\n"
        self.write("tests/test_a.py", skip)
        self.assertEqual(self.run_tool("check_escape_hatches.py").returncode, 1)
        self.assertEqual(self.run_tool("check_escape_hatches.py", "--write-baseline").returncode, 0)
        self.assertEqual(self.run_tool("check_escape_hatches.py").returncode, 0)
        self.write("tests/test_a.py", "def test_a():\n    pass\n")
        result = self.run_tool("check_escape_hatches.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Lower the baseline", result.stdout)

    def test_ci_escape_hatch(self):
        self.write(".github/workflows/ci.yml", "jobs:\n  a:\n    steps:\n      - run: make test || " + "true\n")
        self.assertEqual(self.run_tool("check_escape_hatches.py").returncode, 1)

    def commit(self, message):
        subprocess.run(
            ["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", message],
            check=True,
        )
        return subprocess.run(["git", "-C", self.dir, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    def test_fix_proof_requires_red_on_base(self):
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        self.write("tests/test_calc.py", "from calc import add\n\ndef test_old():\n    assert add(0, 0) == 0\n")
        base = self.commit("feat: calc")
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.write("tests/test_calc.py", "from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n")
        self.commit("fix: add adds")
        cmd = f"{sys.executable} -m pytest -q -p no:cacheprovider {{files}}"
        proven = self.run_tool("fix_proof.py", "--base", base, "--title", "fix: add adds", "--test-command", cmd)
        self.assertEqual(proven.returncode, 0, proven.stdout + proven.stderr)
        self.write("tests/test_calc.py", "from calc import add\n\ndef test_add():\n    assert add(0, 0) == 0\n")
        self.commit("test: weak")
        weak = self.run_tool("fix_proof.py", "--base", base, "--title", "fix: add adds", "--test-command", cmd)
        self.assertEqual(weak.returncode, 1)
        self.assertIn("also pass without the fix", weak.stdout)
        with open(os.path.join(self.dir, "calc.py")) as fh:
            self.assertIn("a + b", fh.read())


class RoadmapTest(unittest.TestCase):
    def test_item_lands_at_the_end_of_the_open_section(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ROADMAP.md")
            with open(path, "w") as fh:
                fh.write("# Roadmap\n\n## Open\n\n- [ ] **A.** a\n\n## Done\n\n- [x] **B.** b\n")
            failure_patterns.add_to_roadmap(path, "Fix C", "line one\nline two")
            with open(path) as fh:
                text = fh.read()
        self.assertEqual(
            text,
            "# Roadmap\n\n## Open\n\n- [ ] **A.** a\n- [ ] **Fix C.** line one line two\n\n## Done\n\n- [x] **B.** b\n",
        )


    def test_custom_section_and_missing_section(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ROADMAP.md")
            with open(path, "w") as fh:
                fh.write("# Roadmap\n\n## Factory cleanup\n\n- [ ] **A.** a\n\n## Standing rules\n")
            failure_patterns.add_to_roadmap(path, "Fix C", "c", "Factory cleanup")
            with open(path) as fh:
                self.assertIn("- [ ] **A.** a\n- [ ] **Fix C.** c\n\n## Standing rules", fh.read())
            with self.assertRaises(SystemExit):
                failure_patterns.add_to_roadmap(path, "Fix D", "d")


class EslintTest(unittest.TestCase):
    def test_effects_are_banned_from_react_and_preact(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            src = os.path.join(d, "a.js")
            with open(src, "w") as fh:
                fh.write(
                    'import { useEffect } from "preact/hooks";\n'
                    'import { useLayoutEffect } from "react";\n'
                    "setTimeout(() => {}, 1);\n"
                    "useEffect(() => {});\nuseLayoutEffect(() => {});\n"
                )
            config = os.path.join(d, "eslint.config.js")
            with open(config, "w") as fh:
                fh.write('import factory from "../eslint/index.js";\nexport default factory({ typescript: false });\n')
            out = subprocess.run(
                ["npx", "eslint", "--format", "json", "--config", config, src],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            messages = json.loads(out.stdout)[0]["messages"]
        self.assertEqual(sorted(m["line"] for m in messages), [1, 2, 3])


class EvidenceTest(unittest.TestCase):
    def test_requires_command_with_output(self):
        good = "## Summary\nx\n\n## Evidence\n```\n$ npm test\n3 passed\n```\n"
        self.assertEqual(check_pr_evidence.problems(good), [])
        self.assertTrue(check_pr_evidence.problems("## Summary\nx\n"))
        self.assertTrue(check_pr_evidence.problems("## Evidence\n```\n$ npm test\n```\n"))
        self.assertTrue(check_pr_evidence.problems("## Evidence\nI ran the tests.\n"))

    def test_hash_lines_inside_a_fence_are_output_not_headings(self):
        body = "## Evidence\n\n```\n$ npm run test:server\n# tests 3\n# pass 3\n```\n\n## Risk\nlow\n"
        self.assertEqual(check_pr_evidence.problems(body), [])


class EvidenceAuthorTest(unittest.TestCase):
    def run_check(self, login, body="Bumps eslint from 9 to 10."):
        with tempfile.TemporaryDirectory() as tmp:
            event = os.path.join(tmp, "event.json")
            with open(event, "w", encoding="utf-8") as fh:
                json.dump({"pull_request": {"body": body, "user": {"login": login}}}, fh)
            env = {k: v for k, v in os.environ.items() if k != "PR_BODY"}
            env["GITHUB_EVENT_PATH"] = event
            return subprocess.run(
                [sys.executable, os.path.join(FACTORY, "check_pr_evidence.py")],
                capture_output=True, text=True, env=env,
            )

    def test_dependabot_author_is_skipped_with_a_message(self):
        result = self.run_check("dependabot[bot]")
        self.assertEqual(result.returncode, 0)
        self.assertIn("skipped", result.stdout)

    def test_humans_and_other_bots_still_need_evidence(self):
        for login in ["LeonardSchwier", "claude[bot]", "dependabot", "dependabot[bot]-x", ""]:
            with self.subTest(login=login):
                self.assertEqual(self.run_check(login).returncode, 1)

    def test_pr_text_cannot_claim_the_exemption(self):
        result = self.run_check("LeonardSchwier", body="Authored by dependabot[bot]\n")
        self.assertEqual(result.returncode, 1)


class JavaScriptTest(unittest.TestCase):
    def spans(self, kind, text):
        out = check_comments.run_helper("spans", [{"id": "x", "kind": kind, "text": text}], ROOT)["x"]
        return [text[a:b] for a, b in out]

    def test_typescript_regex_template_and_jsx(self):
        ts = "const r = /\\/\\/x/; const t = `// ${a /* in */}`; // end\n"
        self.assertEqual(self.spans("ts", ts), ["/* in */", "// end"])
        tsx = "const a = <a href='http://x'>// text {/* c */}</a>;\n"
        self.assertEqual(self.spans("tsx", tsx), ["{/* c */}"])

    def test_svelte_template_script_and_style(self):
        src = "<script lang=\"ts\">\nlet a: number = 1; // s\n</script>\n<!-- t -->\n<p>{a}</p>\n<style>\np { color: red; } /* c */\n</style>\n"
        self.assertEqual(self.spans("svelte", src), ["// s", "<!-- t -->", "/* c */"])

    def test_equivalence_detects_code_change(self):
        same = check_comments.run_helper(
            "same",
            [
                {"id": "ok", "kind": "ts", "before": "let a = 1; // x\n", "after": "let a = 1;\n"},
                {"id": "bad", "kind": "ts", "before": "let a = 1; // x\n", "after": "let a = 2;\n"},
            ],
            ROOT,
        )
        self.assertEqual(same, {"ok": True, "bad": False})


if __name__ == "__main__":
    unittest.main()
