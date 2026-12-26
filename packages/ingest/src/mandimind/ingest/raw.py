"""Immutable raw store with provenance.

Every byte MandiMind uses enters through here. A raw file is written once and never edited:

    data/raw/<source>/<key>/<sha256[:16]><suffix>      the payload (gzip if ``compress``)
    data/raw/<source>/_manifest.jsonl                  one provenance record per write

``key`` is the logical name of a request (``prices/63/2024-01``). Fetching the same key again
adds a new version beside the old one, so a later revision by the provider never overwrites what
an earlier model run saw. ``latest(source, key)`` returns the newest version.

The sha256 is taken over the payload exactly as the provider sent it (before our gzip), so it can
be checked against a fresh download.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MANIFEST = "_manifest.jsonl"


class RawIntegrityError(RuntimeError):
    """A raw file no longer matches the checksum recorded when it was stored."""


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where a raw file came from. Serialised one per line in ``_manifest.jsonl``."""

    source: str
    key: str
    url: str
    retrieved_at: datetime
    sha256: str
    path: str  # relative to the raw root, POSIX separators
    size_bytes: int
    license: str
    compressed: bool = False
    params: dict[str, Any] = field(default_factory=dict)
    note: str | None = None

    def to_json(self) -> str:
        d = asdict(self)
        d["retrieved_at"] = self.retrieved_at.isoformat()
        return json.dumps(d, sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> Provenance:
        d = json.loads(line)
        d["retrieved_at"] = datetime.fromisoformat(d["retrieved_at"])
        return cls(**d)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_key(key: str) -> str:
    parts = [p for p in key.replace("\\", "/").split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        msg = f"invalid raw key: {key!r}"
        raise ValueError(msg)
    return "/".join(parts)


class RawStore:
    """Append-only store rooted at ``data/raw``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _manifest(self, source: str) -> Path:
        return self.root / source / MANIFEST

    def put(
        self,
        source: str,
        key: str,
        payload: bytes,
        *,
        url: str,
        license: str,
        suffix: str,
        compress: bool = False,
        params: dict[str, Any] | None = None,
        note: str | None = None,
        retrieved_at: datetime | None = None,
    ) -> Provenance:
        """Store ``payload`` and append its provenance. Identical payloads are stored once."""
        key = _safe_key(key)
        digest = sha256_bytes(payload)
        name = f"{digest[:16]}{suffix}{'.gz' if compress else ''}"
        rel = f"{source}/{key}/{name}"
        target = self.root / rel
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            body = gzip.compress(payload, mtime=0) if compress else payload
            tmp = target.with_name(target.name + ".part")
            tmp.write_bytes(body)
            tmp.replace(target)
        prov = Provenance(
            source=source,
            key=key,
            url=url,
            retrieved_at=retrieved_at or datetime.now(UTC),
            sha256=digest,
            path=rel,
            size_bytes=len(payload),
            license=license,
            compressed=compress,
            params=params or {},
            note=note,
        )
        manifest = self._manifest(source)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        with manifest.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(prov.to_json() + "\n")
        return prov

    def records(self, source: str) -> Iterator[Provenance]:
        manifest = self._manifest(source)
        if not manifest.exists():
            return
        with manifest.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield Provenance.from_json(line)

    def latest_by_key(self, source: str, prefix: str = "") -> dict[str, Provenance]:
        """Newest version of every key under ``prefix``."""
        out: dict[str, Provenance] = {}
        for rec in self.records(source):
            if not rec.key.startswith(prefix):
                continue
            prev = out.get(rec.key)
            if prev is None or rec.retrieved_at >= prev.retrieved_at:
                out[rec.key] = rec
        return out

    def latest(self, source: str, key: str) -> Provenance | None:
        key = _safe_key(key)
        return self.latest_by_key(source, key).get(key)

    def read(self, prov: Provenance) -> bytes:
        """Read a payload back and verify its checksum."""
        body = (self.root / prov.path).read_bytes()
        data = gzip.decompress(body) if prov.compressed else body
        if sha256_bytes(data) != prov.sha256:
            msg = f"{prov.path}: sha256 mismatch (file changed after it was stored)"
            raise RawIntegrityError(msg)
        return data
