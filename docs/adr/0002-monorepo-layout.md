# 0002. Monorepo layout: uv workspace, `mandimind.*` namespace, npm for the web app

- Status: accepted
- Date: 2026-12-22

## Context

There are seven Python libraries, an API and an orchestration package. Each team member owns
some of them, and they share one lockfile so that results are reproducible. There is one
TypeScript app.

## Decision

- **Python:** a single [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/).
  - Members are `packages/*`, `apps/api` and `pipelines`. One `uv.lock` pins every dependency
    for every member.
  - Each member is a src-layout distribution (`mandimind-ingest`, ...) contributing to the
    implicit namespace package `mandimind`. Code imports `mandimind.ingest`, `mandimind.common`,
    and so on.
  - The build backend is hatchling.
  - Docker images install only the member they need (`uv sync --package`), so the API image
    does not carry PyTorch.
- **Web:** `apps/web` uses **npm** with a committed `package-lock.json`. The proposal said pnpm,
  but there is a single JS package, so pnpm's workspace features add nothing. `corepack enable`
  also needs admin rights on a default Windows Node install. npm works everywhere with zero
  setup.

## Alternatives considered

- *One big `mandimind` package.* This is simpler, but ownership boundaries blur and the API
  image would pull in every ML dependency.
- *Separate repos.* This loses atomic cross-package changes and the single lockfile.
- *Poetry / pip-tools.* These are slower, and their workspace support is weaker than uv's.

## Consequences

- `uv sync` at the root installs everything editable for development.
- mypy runs with `-p mandimind.<pkg>` against the installed namespace.
- A new package needs entries in the root `pyproject.toml` (dependency and source), the
  Dockerfile manifest stage, and the Makefile's `PY_PACKAGES`.
