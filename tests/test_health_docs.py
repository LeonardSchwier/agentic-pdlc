import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FACTORY = os.path.join(ROOT, "factory")
sys.path.insert(0, FACTORY)

import check_docs
import check_health


class Repo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", self.dir], check=True)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, path, text, mode=None):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode:
            os.chmod(full, mode)
        subprocess.run(["git", "-C", self.dir, "add", path], check=True)

    def commit(self, message="chore: step"):
        subprocess.run(
            ["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", message],
            check=True,
        )
        return subprocess.run(["git", "-C", self.dir, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    def run_tool(self, name, *args):
        return subprocess.run(
            [sys.executable, os.path.join(FACTORY, name), "--root", self.dir, *args],
            capture_output=True,
            text=True,
            cwd=self.dir,
        )


class FunctionLengthTest(unittest.TestCase):
    def lengths(self, lang, text):
        return dict(check_health.functions(lang, text))

    def test_python_uses_the_parser(self):
        text = "def a():\n    return 1\n\n\nasync def b():\n    x = '''\n}\n'''\n    return x\n"
        self.assertEqual(self.lengths("python", text), {"a": 2, "b": 5})

    def test_typescript_functions_and_block_arrows(self):
        text = (
            "export async function load(a: string): Promise<void> {\n  const s = '}';\n  use(s);\n}\n"
            "const pick = (a: number) => {\n  return a;\n};\n"
        )
        self.assertEqual(self.lengths("ts", text), {"load": 4, "pick": 3})

    def test_expression_bodies_and_declarations_are_not_measured(self):
        text = "declare function d(): void;\nconst double = (a: number) => a * 2\nfunction real() {\n  return 1;\n}\n"
        self.assertEqual(self.lengths("ts", text), {"real": 3})
        kotlin = "fun twice(a: Int) = a * 2\nfun block(a: Int): Int {\n    return a\n}\n"
        self.assertEqual(self.lengths("kotlin", kotlin), {"block": 3})

    def test_rust_lifetimes_and_trait_declarations(self):
        text = "trait T {\n    fn decl(&self);\n}\npub(crate) fn pick<'a>(a: &'a str, c: char) -> &'a str {\n    if c == '{' { a } else { a }\n}\n"
        self.assertEqual(self.lengths("rust", text), {"pick": 3})


class HealthTest(Repo):
    def test_new_debt_fails_and_the_baseline_only_admits_what_it_recorded(self):
        self.write("big.py", "x = 1\n" * 501)
        failed = self.run_tool("check_health.py")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("big.py (501)", failed.stdout)
        self.assertEqual(self.run_tool("check_health.py", "--write-baseline").returncode, 0)
        self.assertEqual(self.run_tool("check_health.py").returncode, 0)
        self.write("big.py", "x = 1\n" * 502)
        grown = self.run_tool("check_health.py")
        self.assertEqual(grown.returncode, 1)
        self.assertIn("grew from 501 to 502", grown.stdout)
        self.write("big.py", "x = 1\n" * 400)
        shrunk = self.run_tool("check_health.py")
        self.assertEqual(shrunk.returncode, 0)
        self.assertIn("--write-baseline", shrunk.stdout)

    def test_long_function_is_named(self):
        self.write("a.py", "def long():\n" + "    x = 1\n" * 81)
        result = self.run_tool("check_health.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("a.py::long (82)", result.stdout)

    def test_actions_need_a_commit_sha(self):
        sha = "a" * 40
        self.write(
            ".github/workflows/ci.yml",
            "jobs:\n  a:\n    steps:\n"
            "      - uses: actions/checkout@v7\n"
            f"      - uses: actions/setup-node@{sha}\n"
            "      - uses: ./local/action\n",
        )
        result = self.run_tool("check_health.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("actions/checkout@v7 is not pinned", result.stdout)
        self.assertNotIn("setup-node", result.stdout)
        self.assertNotIn("local/action", result.stdout)

    def test_version_ranges_need_a_lockfile(self):
        self.write("package.json", json.dumps({"dependencies": {"left": "^1.2.3", "exact": "1.2.3"}}))
        result = self.run_tool("check_health.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("left@^1.2.3", result.stdout)
        self.assertNotIn("exact@", result.stdout)
        self.write("package-lock.json", "{}")
        self.assertEqual(self.run_tool("check_health.py").returncode, 0)

    def test_ignored_paths_are_skipped(self):
        self.write("vendor/big.py", "x = 1\n" * 600)
        self.write(".factory/ignore", "vendor/\n")
        self.assertEqual(self.run_tool("check_health.py").returncode, 0)


class DocsTest(Repo):
    def test_links_anchors_and_named_scripts(self):
        self.write("docs/guide.md", "# Guide\n\n## Set up\n")
        self.write("tools/run.sh", "#!/bin/sh\necho hi\n", mode=0o755)
        self.write(
            "README.md",
            "# Project\n\n[ok](docs/guide.md#set-up) [web](https://example.org/x.md) [self](#project)\n\n"
            "Run `tools/run.sh`.\n\n```\n[not a link](missing-in-code.md)\n```\n",
        )
        self.assertEqual(self.run_tool("check_docs.py").stdout.splitlines()[-1], "docs check passed")
        self.write(
            "README.md",
            "# Project\n\n[gone](docs/none.md) [anchor](docs/guide.md#nope) ![img](shot.png)\n\nRun `tools/absent.sh`.\n",
        )
        result = self.run_tool("check_docs.py")
        self.assertEqual(result.returncode, 1)
        for expected in ("docs/none.md does not exist", "no heading for #nope", "shot.png does not exist", "tools/absent.sh is named"):
            self.assertIn(expected, result.stdout)

    def test_script_without_execute_bit_and_broken_runnable_block(self):
        self.write("tools/run.sh", "#!/bin/sh\necho hi\n", mode=0o644)
        self.write("README.md", "# P\n\nRun `tools/run.sh`.\n\n```sh runnable\nif then\n```\n")
        result = self.run_tool("check_docs.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not executable", result.stdout)
        self.assertIn("syntax error", result.stdout)

    def test_baseline_admits_recorded_problems_only(self):
        self.write("README.md", "# P\n\n[gone](none.md)\n")
        self.assertEqual(self.run_tool("check_docs.py", "--write-baseline").returncode, 0)
        self.assertEqual(self.run_tool("check_docs.py").returncode, 0)
        self.write("README.md", "# P\n\n[gone](none.md) [also](other.md)\n")
        result = self.run_tool("check_docs.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("other.md", result.stdout)
        self.assertNotIn("none.md does not exist", result.stdout)

    def test_duplicate_headings_get_numbered_anchors(self):
        self.assertEqual(check_docs.anchors("# A b\n\n## A b\n\n## `Code` and [link](x.md)\n"), {"a-b", "a-b-1", "code-and-link"})


class BaselineGuardTest(Repo):
    def guard(self, base):
        return self.run_tool("check_baselines.py", "--base", base)

    def test_escape_baseline_may_shrink_but_not_grow(self):
        self.write(".factory/baseline.json", json.dumps({"sleep-in-test": {"tests/a.py": 2}}))
        base = self.commit()
        self.write(".factory/baseline.json", json.dumps({"sleep-in-test": {"tests/a.py": 1}}))
        self.commit()
        self.assertEqual(self.guard(base).returncode, 0)
        self.write(".factory/baseline.json", json.dumps({"sleep-in-test": {"tests/a.py": 2, "tests/b.py": 1}}))
        self.commit()
        grown = self.guard(base)
        self.assertEqual(grown.returncode, 1)
        self.assertIn("sleep-in-test grew from 2 to 3", grown.stdout)

    def test_a_moved_file_keeps_its_suppressions(self):
        self.write("eslint-suppressions.json", json.dumps({"src/a.ts": {"no-restricted-globals": {"count": 2}}}))
        base = self.commit()
        self.write("eslint-suppressions.json", json.dumps({"src/lib/a.ts": {"no-restricted-globals": {"count": 2}}}))
        self.commit()
        self.assertEqual(self.guard(base).returncode, 0)
        self.write(
            "eslint-suppressions.json",
            json.dumps({"src/lib/a.ts": {"no-restricted-globals": {"count": 2}, "no-restricted-imports": {"count": 1}}}),
        )
        self.commit()
        grown = self.guard(base)
        self.assertEqual(grown.returncode, 1)
        self.assertIn("no-restricted-imports is new at 1", grown.stdout)

    def test_first_baseline_and_new_factory_version_are_allowed(self):
        self.write("a.txt", "a\n")
        base = self.commit()
        self.write(".factory/health-baseline.json", json.dumps({"file_lines": {"a.py": 600}}))
        first = self.commit()
        self.assertEqual(self.guard(base).returncode, 0)
        self.write(".factory/health-baseline.json", json.dumps({"file_lines": {"a.py": 600, "b.py": 700}}))
        self.commit()
        self.assertEqual(self.guard(first).returncode, 1)
        self.write(".github/workflows/ci.yml", "steps:\n  - uses: LeonardSchwier/agentic-pdlc@" + "b" * 40 + "\n")
        self.commit()
        adopted = self.guard(first)
        self.assertEqual(adopted.returncode, 0)
        self.assertIn("changes the pinned agentic-pdlc version", adopted.stdout)

    def test_health_entry_may_not_grow_in_place(self):
        self.write(".factory/health-baseline.json", json.dumps({"file_lines": {"a.py": 600}}))
        base = self.commit()
        self.write(".factory/health-baseline.json", json.dumps({"file_lines": {"a.py": 650}}))
        self.commit()
        grown = self.guard(base)
        self.assertEqual(grown.returncode, 1)
        self.assertIn("file_lines: a.py grew from 600 to 650", grown.stdout)


class RunnerTest(Repo):
    def test_pipe_after_a_test_command_needs_pipefail(self):
        self.write("ci.sh", "#!/bin/sh\nnpm test 2>&1 | tail -5\n")
        result = self.run_tool("check_escape_hatches.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("masked-exit-status", result.stdout)
        self.write("ci.sh", "#!/bin/bash\nset -euo pipefail\nnpm test 2>&1 | tail -5\n")
        self.assertEqual(self.run_tool("check_escape_hatches.py").returncode, 0)
        self.write("ci.sh", "#!/bin/sh\nnpm test || exit 1\ngrep -c x file | sort\n")
        self.assertEqual(self.run_tool("check_escape_hatches.py").returncode, 0)

    def test_evidence_runs_locally_from_a_body_file(self):
        self.write("a.txt", "a\n")
        body = os.path.join(self.dir, "body.md")
        with open(body, "w", encoding="utf-8") as fh:
            fh.write("## Evidence\n```\n$ npm test\n3 passed\n```\n")
        good = self.run_tool("run_checks.py", "--checks", "evidence", "--pr-body", body)
        self.assertEqual(good.returncode, 0, good.stdout)
        with open(body, "w", encoding="utf-8") as fh:
            fh.write("## Summary\nIt works.\n")
        self.assertEqual(self.run_tool("run_checks.py", "--checks", "evidence", "--pr-body", body).returncode, 1)

    def test_fix_proof_quotes_file_names(self):
        self.write("calc.py", "def add(a, b):\n    return a - b\n")
        script = "import os, sys\nsys.path.insert(0, os.getcwd())\nfrom calc import add\nassert add({0}) == {1}\n"
        self.write("tests/test calc.py", script.format("0, 0", 0))
        base = self.commit("feat: calc")
        self.write("calc.py", "def add(a, b):\n    return a + b\n")
        self.write("tests/test calc.py", script.format("2, 2", 4))
        self.commit("fix: add adds")
        command = f"{sys.executable} {{files}}"
        proven = self.run_tool("fix_proof.py", "--base", base, "--title", "fix: add adds", "--test-command", command)
        self.assertEqual(proven.returncode, 0, proven.stdout + proven.stderr)


class EvidenceToolTest(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, os.path.join(FACTORY, "evidence.py"), *args], capture_output=True, text=True)

    def test_block_holds_command_bounded_output_and_exit_status(self):
        loop = f"{sys.executable} -c \"[print(i) for i in range(30)]\""
        result = self.run_tool("--tail", "3", loop)
        self.assertEqual(result.returncode, 0)
        self.assertIn("## Evidence", result.stdout)
        self.assertIn("[27 earlier lines not shown]\n27\n28\n29\n[exit 0]", result.stdout)

    def test_a_failing_command_fails_the_tool_and_shows_its_status(self):
        result = self.run_tool(f"{sys.executable} -c \"raise SystemExit(3)\"")
        self.assertEqual(result.returncode, 1)
        self.assertIn("[exit 3]", result.stdout)


class ReleaseTest(unittest.TestCase):
    def test_readme_names_the_released_version(self):
        with open(os.path.join(ROOT, "package.json"), encoding="utf-8") as fh:
            version = json.load(fh)["version"]
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn(f"v{version}", readme)


if __name__ == "__main__":
    unittest.main()
