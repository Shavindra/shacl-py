# Ten coding principles for shacl-py

A researcher should be able to tell what was checked, reproduce the result
and recover the original data. These principles adapt NASA/JPL’s
[*Power of Ten*](https://doi.org/10.1109/MC.2006.212) and
[DopaMind Writer’s coding standards](https://github.com/DopaMindLabs/writer/blob/develop/CODING_STANDARDS.md)
to scientific metadata and graph processing.

Apply these principles to new and changed code. The
[Python implementation guide](docs/python-standards.md) covers thresholds,
tools and tests.

- **MUST** marks a requirement for correctness or reliability.
- **SHOULD** marks a default. Explain a departure and its trade-offs in review.
- **MAY** marks a permitted choice.

## 1. Simplicity

Control flow **MUST** make success, failure and early termination visible.
A reader **SHOULD** be able to follow a decision from its inputs to its
outcome without reconstructing hidden changes in state.

## 2. Bounded execution

Every traversal and retry **MUST** have a termination condition. Identify
what limits time, memory and open resources. Recursion **MAY** be used
when depth and cycle handling are explicit. If a limit stops an evaluation
early, report what remains unchecked.

## 3. Single responsibility

Each function, module and interface **SHOULD** have one clear purpose.
Domain rules **MUST** be usable independently of the user interface and
storage mechanism. A command and a view that resolve the same reference
should share the decision about its target.

## 4. Explicit contracts

Each public operation **MUST** define its accepted inputs, guarantees,
side effects and failure conditions. Check external values at entry and
enforce domain invariants before publishing a result. A well-formed
identifier can still point to a missing record.

## 5. Type safety

Represent known values and outcomes precisely. Code **MUST** validate
unknown data before treating it as a domain value. Model meaningful
distinctions such as an absent measurement, a zero value and an invalid
reading so callers can handle each one.

## 6. State isolation

Keep state with its owner and make dependencies explicit. An operation
**MUST** leave caller-owned data unchanged unless its contract permits
mutation. It **MAY** update a private working copy or index in place.
One project or session must never affect another through shared state.

## 7. Explicit failure

Distinguish a valid result, a data violation, missing input, an unsupported
feature, incomplete evaluation and an internal failure. An operation
**MUST** communicate which occurred and identify the affected data.
Only a completed evaluation of all requested checks can establish success.

## 8. Data integrity

Preserve source values, identifiers, relationships and provenance.
Transformations **MUST** make any loss or conversion explicit. Validate
changes before writing and protect existing data against interrupted or
conflicting edits. Reading or validating a project **MUST** leave it intact.

## 9. Determinism

Equivalent inputs, configuration and dependency versions **MUST** produce
equivalent results. Define which ordering matters, control randomness and
record the versions of external resources that influence the outcome.
A change in file discovery order must never select a different link target.

## 10. Continuous verification

Automate checks for correctness, regressions and reproducibility. Each
bug fix **MUST** include a test that exposes the original failure. For
behaviour governed by an external specification, identify the supported
version and scope, and use its conformance cases where available.
