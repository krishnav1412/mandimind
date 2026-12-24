"""Write the OpenAPI document to a file so the web app's Zod schemas can be checked against it.

``python -m mandimind.api.openapi apps/web/src/lib/schemas/openapi.json``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from mandimind.api.main import create_app
from mandimind.common import Settings


def build_spec() -> dict[str, Any]:
    # The spec does not depend on the database; a placeholder URL keeps this runnable offline.
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql+asyncpg://openapi:openapi@127.0.0.1:1/openapi"),
    )
    spec: dict[str, Any] = create_app(settings).openapi()
    return spec


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m mandimind.api.openapi <output.json>")
    out = Path(args[0])
    out.write_text(
        json.dumps(build_spec(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
