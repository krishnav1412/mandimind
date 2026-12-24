# 0006. Task runner: GNU make

- Status: accepted
- Date: 2026-12-22

## Context

The spec names `make dev`, `make backfill`, `make evaluate` and `make paper-assets`. CI runs on
Linux; the team develops on Windows (and possibly macOS).

## Decision

We use a root `Makefile` (GNU make 4.x).
- On Windows, install it with `winget install ezwinports.make`.
- Recipes are written without shell-specific syntax: no pipes, `&&` chains, `$(shell ...)` or
  inline env assignment. They therefore run the same under cmd, Git Bash and Linux sh.
- Environment variables are passed with make's own `export` on target-specific variables.

## Alternatives considered

- *just.* It has nicer syntax, but it is one more tool to install everywhere and the spec
  already speaks make.
- *Python task runners (invoke, nox).* They would need the venv before they can bootstrap the
  venv.

## Consequences

- Anything that needs real scripting goes in a Python module (`python -m mandimind....`) or a
  Node script, called from make.
