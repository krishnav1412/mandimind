from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from mandimind.ingest.catalog import Catalog, UnknownCommodityError, squash
from mandimind.ingest.raw import RawIntegrityError, RawStore, sha256_bytes

CONFIG = Path(__file__).resolve().parents[3] / "config"


def test_put_is_content_addressed_and_versioned(tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    t1 = datetime(2026, 1, 1, tzinfo=UTC)
    t2 = datetime(2026, 2, 1, tzinfo=UTC)
    a = store.put("src", "k/2024-01", b"one", url="u", license="L", suffix=".json", retrieved_at=t1)
    b = store.put("src", "k/2024-01", b"two", url="u", license="L", suffix=".json", retrieved_at=t2)
    assert a.path != b.path  # a revision never overwrites what was seen before
    assert store.latest("src", "k/2024-01") == b
    assert store.read(a) == b"one"
    assert a.sha256 == sha256_bytes(b"one")
    assert len(list(store.records("src"))) == 2


def test_compressed_payload_checksums_the_original_bytes(tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    p = store.put("src", "k", b'{"a":1}', url="u", license="L", suffix=".json", compress=True)
    assert p.path.endswith(".json.gz")
    assert p.sha256 == sha256_bytes(b'{"a":1}')
    assert store.read(p) == b'{"a":1}'


def test_tampered_file_is_detected(tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    p = store.put("src", "k", b"original", url="u", license="L", suffix=".txt")
    (tmp_path / p.path).write_bytes(b"edited")
    with pytest.raises(RawIntegrityError):
        store.read(p)


@pytest.mark.parametrize("key", ["", "../escape", "a/../../b"])
def test_rejects_unsafe_keys(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="invalid raw key"):
        RawStore(tmp_path).put("src", key, b"x", url="u", license="L", suffix=".txt")


def test_catalog_has_six_pulses_with_unique_codes() -> None:
    cat = Catalog.load(CONFIG)
    assert cat.slugs == ("masur", "tur", "chana", "moong", "urad", "dry_peas")
    assert cat.by_code(49).slug == "tur"


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        # Both Agmarknet eras, as returned by data.gov.in (checked 2026-12-24).
        ("Lentil (Masur)(Whole)", "masur"),
        ("Lentil(Masur)(Whole)", "masur"),
        ("Arhar (Tur/Red Gram)(Whole)", "tur"),
        ("Red gram/Arhar/Tur(whole)", "tur"),
        ("Bengal Gram(Gram)(Whole)", "chana"),
        ("Green Gram (Moong)(Whole)", "moong"),
        ("Black Gram(Urd Beans)(Whole)", "urad"),
        ("Peas(Dry)", "dry_peas"),
        ("  lentil ( masur ) ( whole ) ", "masur"),
    ],
)
def test_commodity_names_from_both_eras_normalise(name: str, slug: str) -> None:
    assert Catalog.load(CONFIG).slug_for_name(name) == slug


def test_unknown_commodity_is_an_error_not_a_guess() -> None:
    with pytest.raises(UnknownCommodityError):
        Catalog.load(CONFIG).slug_for_name("Lentil Dal (split)")


def test_squash_ignores_spacing_around_brackets() -> None:
    assert squash("Green Gram (Moong) (Whole)") == squash("green gram(moong)(whole)")
