# 0009. Configuration and secrets

- Status: accepted
- Date: 2026-12-22

## Decision

- **Settings:** all runtime settings live in one `pydantic-settings` class
  (`mandimind.common.config.Settings`). They are read from `MM_*` environment variables and an
  optional `.env`, and `.env.example` documents every one.
- **Database URL:** it is a `SecretStr`, so it never appears in `repr`, logs or JSON dumps. The
  health probe reports only the exception class on failure, never the DSN.
- **Prod guard:** `MM_ENV=prod` refuses to start with the local dev database credentials.
- **LLM model:** the policy agent's model name is `MM_LLM_MODEL`, which has no default in code.
- **Production secrets:** these live in AWS Secrets Manager (M8) and are injected as environment
  variables. `.env` files are git-ignored and also blocked by a pre-commit hook.

## Consequences

- Tests construct `Settings(_env_file=None, ...)` explicitly, so a developer's `.env` can never
  change test results.
