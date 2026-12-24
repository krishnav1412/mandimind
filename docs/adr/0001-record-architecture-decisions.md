# 0001. Record architecture decisions

- Status: accepted
- Date: 2026-12-22
- Deciders: Krishnav Agarwal, Shreyash Gavhane, Hridham Saha

## Context

MandiMind is built by three people over several months and has to be defended in a viva and a
paper. Anyone should be able to answer "why is it built this way?" without relying on memory.

## Decision

We keep Architecture Decision Records in `docs/adr/` using a short MADR-style template:
context, decision, alternatives considered, consequences. They are numbered sequentially and
never rewritten. A changed decision gets a new ADR that supersedes the old one, and the old one's
status is updated to point at it. Any deviation from the stack in `docs/BUILD_PROMPT.md` §2
needs an ADR.

## Consequences

- Each ADR is a ready-made viva answer.
- Writing one costs about fifteen minutes, which is cheap next to re-arguing a decision.
