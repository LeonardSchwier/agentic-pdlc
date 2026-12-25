# Agents in this repository

This repository is the factory every other project consumes. `README.md` lists its practices, and they apply here first: the CI runs this repository's own checks on itself.

When a consumer reports a false positive or a missed case, add a failing test in `tests/test_factory.py` first, then fix the check. A new rule is run against the consumers before release; one that fails on their main branch ships with the pull requests that fix or baseline it. Release by setting the version in `package.json` and `README.md`, tagging `vX.Y.Z` and moving `v1`. Then create a GitHub release for the tag and attach the file that `npm pack` writes from a clean checkout of it: the install command in `README.md` points to that file.
