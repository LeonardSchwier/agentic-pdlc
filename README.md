# agentic-pdlc

Deterministic checks for repositories that coding agents build. One versioned package, consumed by every project, so a rule is fixed once and no agent can weaken it inside a single repository.

The practices come from Lauren Tan's talk "All Code Is Slop (Except Mine)" and Zach Lloyd's talks on self-improving software factories (AI Engineer 2026), plus lessons from running agents on [leotheca](https://github.com/LeonardSchwier/leotheca) and from a second project that runs a queue of parallel workers.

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
14. **A baseline only shrinks, and the gate proves it.** A baseline that an agent can raise in the same pull request as the new violation records nothing. The `baselines` check compares every baseline and suppression file with the base branch and fails when one grew.
15. **Evidence comes from a tool.** Typed evidence drifts from what ran. `factory/evidence.py` runs the commands and prints the `## Evidence` section with their real output and exit status.
16. **The same checks run on the laptop and in CI.** One command, `run_checks.py`, runs both. A project that copies the checks into its own script ends up with two rule sets.
17. **A worker's report is a claim, not evidence.** Whoever integrates the work runs the checks again on the exact tree and reads the output. An agent that receives your hypothesis tends to return it confirmed, so a reviewer gets the diff and not the conclusion.
18. **Read the exit status.** A test command piped into `tail` or `grep` returns the status of the pipe, not of the tests. The `masked-exit-status` rule fails such a line when `pipefail` is off.
19. **Pin what you run.** Actions are pinned to a commit SHA, images to a tag or digest, packages through a lockfile. The `health` check lists every input that can change without a commit.

### The outer loop: a factory that improves itself

20. **Failure patterns become work items.** A weekly job reads failed CI runs. A failure that recurs across three or more pull requests becomes an item in `ROADMAP.md`, or a GitHub issue in repositories without one, asking for a check that removes the mistake at its root.
21. **The factory is code.** Checks, rules and the scheduled jobs live in this repository and are versioned; consumers pin a release and take updates through pull requests.
22. **Build the inner loop first.** An outer loop that automates a sloppy inner loop produces more slop, faster. Turn on release fuzz-and-fix agents only once every repository passes these checks.
23. **Workers get lessons, not the rule book.** A worker reads its task, a short fixed rule block and a list of one-line lessons. When reviews or checks find the same kind of defect in several changes, add one lesson; when the defect stops appearing, delete it. A lesson never weakens a test, approval or security rule.
24. **One owner per change, and capacity is a ceiling.** A coherent change has one owner, and its follow-up fixes go back to that owner with the review attached. Parallel workers are for independent work only. An empty slot is not a reason to start a job.
25. **Escalate after two failed attempts.** Routine work goes to the cheapest model that passes the checks. Security and safety work, and anything that failed twice, goes to a stronger model, with the reason recorded.
26. **Keep the context small.** Give a worker the interfaces and fixtures it needs, bounded excerpts of logs and the changed paths. Whole logs and whole histories cost more than the task and hide the failure line.
27. **Measure before you claim.** A queue return, a commit and a passing offline test are three different things. Count a change as done when an independent check accepted it, and record what you could not measure as unknown.

## What the checks do

| Check | Fails when | Fix |
| --- | --- | --- |
| `comments` | any comment in `.py .rs .kt .kts .sh .css .html .ts .tsx .js .jsx .mjs .cjs .svelte` files, including doc comments, docstrings and suppressions | `--fix` deletes them and proves the parsed code is unchanged; it leaves tool directives in place for you to move into config |
| `escape-hatches` | skipped or focused tests, sleeps in tests, ignored failures in CI and scripts, a test or build command piped into another command without `pipefail` | fix the cause; existing instances go into `.factory/baseline.json`, which may only shrink |
| `baselines` | a pull request grows `.factory/baseline.json`, `.factory/health-baseline.json`, `.factory/docs-baseline.json` or `eslint-suppressions.json` compared with its base | fix the new finding; totals are compared per rule, so moving a file keeps its entries. Growth passes only in the pull request that changes the pinned agentic-pdlc version |
| `evidence` | the PR body has no `## Evidence` section with a `$ command` and its output | paste what you ran and what it printed; skipped for pull requests authored by `dependabot[bot]`, decided from the author login in the event payload and never from PR text |
| `fix-proof` | a `fix:` PR without a test that fails on the base code and passes on the PR | write the test that reproduces the bug |
| `health` (opt-in) | a source file over 500 lines, a function over 80 lines, a leftover task marker, an action that is not pinned to a commit SHA, an image without a tag or digest, a package range without a lockfile, a tracked file over 1 MB | split, pin or remove it; `check_health.py --write-baseline` records existing debt in `.factory/health-baseline.json` |
| `docs` (opt-in) | a relative Markdown link, image or heading anchor that does not resolve, a script named in a `README.md` that does not exist or is not executable, a block tagged `sh runnable` that does not parse | fix the link or the name; `check_docs.py --write-baseline` records existing problems in `.factory/docs-baseline.json` |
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
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          fetch-depth: 0
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce
        with:
          node-version: 22
      - run: npm ci
      - uses: LeonardSchwier/agentic-pdlc@v1.4.0
        with:
          checks: comments,escape-hatches,baselines,evidence,fix-proof,health,docs
          fix-proof-test-command: npx vitest run {files}
```

JavaScript, TypeScript and Svelte files are parsed with the repository's own `typescript` and `svelte` packages, so run the check after `npm ci`. Repositories without JavaScript skip the Node steps. `fetch-depth: 0` is needed: `baselines` and `fix-proof` read the base commit. Then make the `factory` job a required status check.

Without `checks`, the action runs `comments`, `escape-hatches`, `baselines`, `evidence` and `fix-proof`. Pin the action to a release tag or, better, to its commit SHA, and let Dependabot propose the next one. A workflow on the moving `v1` tag gets every new rule on the day of its release, with no pull request in which to fix or baseline what the rule finds.

### On your machine

The same runner works in a checkout. Run it before you push:

```sh
python3 node_modules/agentic-pdlc/factory/run_checks.py --base origin/main --pr-title "fix: the title" --pr-body body.md
python3 node_modules/agentic-pdlc/factory/evidence.py "npm test" "npm run lint" > evidence.md
```

`evidence.py` keeps the last 15 lines of each command (`--tail` changes that), prints the exit status, and fails when a command fails.

### ESLint

```sh
npm install --save-dev https://github.com/LeonardSchwier/agentic-pdlc/releases/download/v1.4.0/agentic-pdlc-1.4.0.tgz
```

Install the package file from the release, not the git repository: npm 12 refuses git dependencies unless `--allow-git` is set. The lockfile records the integrity hash of this file. GitHub can regenerate its automatic source archives, and their hash can then change.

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
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
      - uses: LeonardSchwier/agentic-pdlc/failure-patterns@v1.4.0
        with:
          token: ${{ secrets.FACTORY_TOKEN }}
```

With a `ROADMAP.md`, new items are added as `- [ ] **Title.** ...` at the end of the `## Open` section (set `roadmap-section` for another heading; the job fails rather than guess when the heading is missing) in a pull request that merges itself once its checks pass. Pull requests opened with the default `GITHUB_TOKEN` do not start other workflows, so pass a token that does. Repositories that manage their roadmap with their own tool pass `roadmap-command`, which receives `FACTORY_ITEM_TITLE` and `FACTORY_ITEM_BODY`. Without a roadmap, each pattern becomes an issue labelled `failure-pattern`.

## Versions

Tags follow semver, and `v1` moves to the newest `v1.x.y`. A new rule or a stricter check is a minor version; consumers take it through a normal pull request that moves the pin and fixes or baselines what the rule finds. That pull request is the only one in which the `baselines` check lets a baseline grow.

## Develop

```sh
npm ci
python3 -m pip install pytest
python3 -m unittest discover -s tests -v
```
