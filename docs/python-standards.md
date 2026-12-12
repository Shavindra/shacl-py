# Python implementation guide

Use the [ten coding principles](../CODING_STANDARDS.md) when designing and
reviewing changes to shacl-py. This guide applies them to Python 3.14+.
The thresholds below apply to the functions being introduced or changed.

## Size and complexity

| Measure | Target | How to check |
| --- | ---: | --- |
| Cyclomatic complexity | ≤ 10 per function | Ruff C901 |
| Nested blocks | ≤ 4 levels | Ruff PLR1702 |
| Function length | ≤ 50 lines | Review |
| Parameters | ≤ 4 total | Review |
| Positional parameters | ≤ 3 | Review |
| Line length | 88 characters | Ruff formatter target |

Count positional-only and positional-or-keyword parameters towards both
parameter limits. Include keyword-only parameters in the total. Exclude
the implicit receiver (`self` or `cls`). A review threshold prompts a
design check. Keep a longer function together when splitting it would
hide a single coherent operation. Explain the trade-off in review.

Run this additional check on the modules you change. PLR1702 currently
requires Ruff’s preview mode. The command scans whole files, so compare
findings with the original revision when reviewing existing code.

```sh
ruff check --preview --select C901,PLR1702 \
  --config 'lint.mccabe.max-complexity=10' \
  --config 'lint.pylint.max-nested-blocks=4' src/shacl_py
```

## Contracts and types

- Annotate public parameters and return values. Use strict static checking
  for new interfaces. Prefer precise unions, dataclasses and `TypedDict`
  for known structures. Narrow `object` at entry. Avoid `Any` and unchecked
  casts that hide an unresolved contract.
- Validate external documents, paths, identifiers and references at runtime.
  Raise specific exceptions for invalid input. Python can remove `assert`
  under optimisation. Preserve the cause with `raise ... from error` when
  adding context.
- Check both structure and meaning. For example, a collection ID may be
  a non-blank string or an integer. Reject booleans explicitly because
  `bool` subclasses `int`. Accept zero. Check for collisions after
  normalisation within the collection that owns the ID.

## Boundaries and resources

Keep parsing, domain validation, transformation and presentation separate.
Pass the domain layer its inputs explicitly. Keep filesystem access,
network calls and session state at the edges. Reuse the same domain rules
for the command line, record pages and graph.

Use context managers for files, locks and temporary directories. Bound
caches and external calls. Stream large inputs where possible. For an
inheritance chain, track the active path to detect cycles. A shared
ancestor on two independent paths is valid. For graph reachability, track
visited records by their full identity and preserve distinct edges.

Prefer frozen dataclasses for shared values. A frozen dataclass can still
contain a mutable list, so check ownership of nested values. For writes,
stage and validate changes, detect concurrent edits and provide recovery
if a later step fails.

## Evidence for review

Choose tests that exercise the contract the change affects.

| Change | Evidence |
| --- | --- |
| Identifier handling | Accept `0`, reject `true`, detect `7` and `"7"` in the same collection, and allow reuse across collections. |
| Relationship resolution | Check valid, missing and ambiguous targets. Verify that the CLI, page and graph agree. |
| Traversal | Test a cycle, a shared ancestor and a depth limit. A stopped traversal must report incomplete evaluation. |
| Validation | Distinguish invalid data from unavailable input, unsupported rules and execution errors. Only a complete, successful check may report conformance. |
| Metadata edits | Check that a second identical operation preserves the files and a failed write preserves or restores the originals. |
| Reproducibility | Vary discovery order and repeat with the same configuration, schema versions and random seed. Compare meaningful results. |
| Specification support | Identify the supported dialect or version and run applicable published cases alongside local regression tests. |

## Local checks and CI

Follow the [development setup](local-setup.md#development). Install
Playwright’s Chromium headless shell for browser tests, then run the
checks from the repository root.

```sh
python -m playwright install --only-shell chromium
ruff check .
ruff format --check .
python -m pytest -q
python -m build
shacl-py validate examples/equipment-inventory
```

[CI](../.github/workflows/checks.yml) checks the distributions, validates
example projects with the base and research installs, and runs Ruff and
pytest. The [Ruff configuration](../pyproject.toml) uses the default rules.
Review complexity, nesting and strict typing separately. CI does not yet
run those additional checks. Resolve failures at their source and keep the
checks enabled.
