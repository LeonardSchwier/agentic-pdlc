# Agents in this repository

This repository is the factory every other project consumes. `README.md` lists its practices, and they apply here first: the CI runs this repository's own checks on itself.

When a consumer reports a false positive or a missed case, add a failing test in `tests/test_factory.py` first, then fix the check. Release by tagging `vX.Y.Z` and moving `v1`.
