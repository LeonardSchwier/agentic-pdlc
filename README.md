# agentic-pdlc

Deterministic checks for repositories that coding agents build. One versioned package, consumed by every project, so a rule is fixed once and no agent can weaken it inside a single repository.

The practices come from Lauren Tan's talk "All Code Is Slop (Except Mine)" and Zach Lloyd's talks on self-improving software factories (AI Engineer 2026), plus three lessons from running agents on [leotheca](https://github.com/LeonardSchwier/leotheca).

## Practices

### The inner loop: checks, not prose

1. **Fix order.** When an agent makes a mistake, fix it as high up this list as possible: change the design so the mistake cannot be written, add a lint rule or check, use the type system, add a test, add runtime verification. A line in `AGENTS.md` is the last resort.
2. **Turn every correction into a check.** A mistake that happened twice will happen again. Prose in a rules file is a suggestion; a failing check is not.
3. **No line in `AGENTS.md` when a lint rule would work.** Delete prose rules once a check enforces them.
4. **No comments in code.** Comments go stale, humans skip them, and agents use them to justify workarounds. The only exception is a shebang. Tool suppressions live in the tool's config file, where they are visible and reviewable.
5. **No timer or sleep workarounds.** `setTimeout`, `setInterval`, `requestAnimationFrame` and `requestIdleCallback` are banned outside one designated scheduler module; fixed sleeps are banned in tests. Wait for the event, promise or state change itself.
6. **Ban features that need nuance.** React `useEffect`, Svelte `$effect` and TypeScript `any` are banned outside designated modules.
7. **Clean up old patterns, not just new ones.** Agents copy what they see. A new rule ships with the cleanup of every existing instance; when an instance needs a real refactor, it goes into a baseline that may only shrink.
8. **Error messages name the root cause.** Every check says what to do instead, so the agent fixes the cause rather than patching around the message.
9. **The codebase is the prompt.** It is the largest input every agent reads, so the code itself carries the standards.

### Verification

10. **Verify before you review.** Required checks pass before anyone reviews, and the PR body shows the commands and their real output. Review reads verification results.
11. **Never skip verification to ship faster.** Skipped or focused tests, `continue-on-error`, `|| true`, `set +e` and `--no-verify` fail the build.
12. **A fix proves itself.** A `fix:` PR must change a test that fails on the base code and passes on the PR. A test that was already green proves nothing.
13. **Branch protection is the real gate.** A check that is not required protects nothing; make every check here a required status check.

### The outer loop: a factory that improves itself

14. **Failure patterns become work items.** A weekly job reads failed CI runs. A failure that recurs across three or more pull requests becomes an item in `ROADMAP.md`, or a GitHub issue in repositories without one, asking for a check that removes the mistake at its root.
15. **The factory is code.** Checks, rules and the scheduled jobs live in this repository and are versioned; consumers pin a tag and take updates through pull requests.
16. **Build the inner loop first.** An outer loop that automates a sloppy inner loop produces more slop, faster. Turn on release fuzz-and-fix agents only once every repository passes these checks.

## What the checks do

| Check | Fails when | Fix |
| --- | --- | --- |
| `comments` | any comment in `.py .rs .kt .kts .sh .css .html .ts .tsx .js .jsx .mjs .cjs .svelte` files, including doc comments, docstrings and suppressions | `--fix` deletes them and proves the parsed code is unchanged; it leaves tool directives in place for you to move into config |
| `escape-hatches` | skipped or focused tests, sleeps in tests, ignored failures in CI and scripts | fix the cause; existing instances go into `.factory/baseline.json`, which may only shrink |
| `evidence` | the PR body has no `## Evidence` section with a `$ command` and its output | paste what you ran and what it printed; skipped for pull requests authored by `dependabot[bot]`, decided from the author login in the event payload and never from PR text |
| `fix-proof` | a `fix:` PR without a test that fails on the base code and passes on the PR | write the test that reproduces the bug |
| ESLint `agentic-pdlc/eslint` | timers, effects or `any` outside designated modules | the message names the alternative; existing instances go into ESLint's `eslint-suppressions.json` |

Paths listed in `.factory/ignore` (one glob or `dir/` per line) are skipped, for vendored and generated files only.

## Use it

### CI

```yaml
on:
  pull_request:
  push:
    branches: [main]
jobs:
  factory:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: actions/setup-node@v7
        with:
          node-version: 22
      - run: npm ci
      - uses: LeonardSchwier/agentic-pdlc@v1
        with:
          fix-proof-test-command: npx vitest run {files}
```

JavaScript, TypeScript and Svelte files are parsed with the repository's own `typescript` and `svelte` packages, so run the check after `npm ci`. Repositories without JavaScript skip the Node steps. Then make the `factory` job a required status check.

### ESLint

```sh
npm install --save-dev github:LeonardSchwier/agentic-pdlc#v1.0.0
```

```js
import factory from "agentic-pdlc/eslint";

export default [
  ...yourConfig,
  ...factory({ timerModules: ["src/lib/scheduler.ts"], effectModules: ["src/hooks/useSubscription.ts"] }),
];
```

Record existing violations once with `npx eslint . --suppress-rule no-restricted-globals --suppress-rule no-restricted-properties --suppress-rule no-restricted-imports --suppress-rule no-restricted-syntax --suppress-rule @typescript-eslint/no-explicit-any`. ESLint fails when a suppression is no longer needed, so the file only shrinks. The shared config owns `no-restricted-globals`, `no-restricted-properties`, `no-restricted-imports` and `no-restricted-syntax`; a later config that sets these rules replaces its entries.

### Failure patterns

```yaml
on:
  schedule:
    - cron: "0 6 * * 1"
  workflow_dispatch:
permissions:
  actions: read
  contents: write
  issues: write
  pull-requests: write
jobs:
  patterns:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: LeonardSchwier/agentic-pdlc/failure-patterns@v1
        with:
          token: ${{ secrets.FACTORY_TOKEN }}
```

With a `ROADMAP.md`, new items are added as `- [ ] **Title.** ...` at the end of the `## Open` section (set `roadmap-section` for another heading; the job fails rather than guess when the heading is missing) in a pull request that merges itself once its checks pass. Pull requests opened with the default `GITHUB_TOKEN` do not start other workflows, so pass a token that does. Repositories that manage their roadmap with their own tool pass `roadmap-command`, which receives `FACTORY_ITEM_TITLE` and `FACTORY_ITEM_BODY`. Without a roadmap, each pattern becomes an issue labelled `failure-pattern`.

## Versions

Tags follow semver, and `v1` moves to the newest `v1.x.y`. A new rule or a stricter check is a minor version; consumers take it through a normal pull request that fixes or baselines what it finds.

## Develop

```sh
npm ci
python3 -m pip install pytest
python3 -m unittest discover -s tests -v
```
