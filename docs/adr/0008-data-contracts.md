# 0008. Data contracts at every boundary

- Status: accepted
- Date: 2026-12-22

## Decision

| Boundary | Contract | Enforced by |
|---|---|---|
| Lake tables (Parquet) | Pandera `DataFrameModel` (Polars backend) per table | pipeline step fails on violation |
| Serving DB | Alembic migrations + SQLAlchemy models | `alembic upgrade head` in CI against PostGIS |
| API responses | Pydantic v2 `response_model` | FastAPI; OpenAPI generated from it |
| Web ← API | Zod schema per response | runtime `safeParse` + contract test vs `openapi.json` |
| LLM extraction (M4) | JSON Schema tool definition + Pydantic validation | rejected outputs go to the review queue |

## Consequences

- A schema change is a visible diff in one place, and every downstream check runs in CI.
- Synthetic fixtures in tests are named `synthetic_*` (BUILD_PROMPT §0.1).
