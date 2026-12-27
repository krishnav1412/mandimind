"""The commodity catalogue (``config/commodities.toml``) and name normalisation."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

_SPACE = re.compile(r"\s+")


def fold(text: str) -> str:
    """Case- and whitespace-insensitive form used for every name lookup."""
    return _SPACE.sub(" ", text.replace("\u00a0", " ")).strip().casefold()


def squash(text: str) -> str:
    """``fold`` and also ignore spaces next to brackets and slashes (``Lentil (Masur)``)."""
    return re.sub(r"\s*([()/])\s*", r"\1", fold(text))


@dataclass(frozen=True, slots=True)
class Commodity:
    slug: str
    label: str
    agmarknet_code: int
    names: tuple[str, ...]
    crop_stats_name: str


class UnknownCommodityError(KeyError):
    pass


@dataclass(frozen=True, slots=True)
class Catalog:
    commodities: tuple[Commodity, ...]

    @classmethod
    def load(cls, config_dir: Path) -> Catalog:
        with (config_dir / "commodities.toml").open("rb") as fh:
            raw = tomllib.load(fh)
        items = tuple(
            Commodity(
                slug=c["slug"],
                label=c["label"],
                agmarknet_code=int(c["agmarknet_code"]),
                names=tuple(c["names"]),
                crop_stats_name=c["crop_stats_name"],
            )
            for c in raw["commodity"]
        )
        slugs = [c.slug for c in items]
        codes = [c.agmarknet_code for c in items]
        if len(set(slugs)) != len(slugs) or len(set(codes)) != len(codes):
            msg = "commodities.toml: slugs and agmarknet codes must be unique"
            raise ValueError(msg)
        return cls(items)

    @property
    def slugs(self) -> tuple[str, ...]:
        return tuple(c.slug for c in self.commodities)

    def by_slug(self, slug: str) -> Commodity:
        for c in self.commodities:
            if c.slug == slug:
                return c
        raise UnknownCommodityError(slug)

    def by_code(self, code: int) -> Commodity:
        for c in self.commodities:
            if c.agmarknet_code == code:
                return c
        raise UnknownCommodityError(code)

    def name_index(self) -> dict[str, str]:
        """Squashed commodity name -> slug, for sources that give names but no code."""
        index: dict[str, str] = {}
        for c in self.commodities:
            for name in c.names:
                key = squash(name)
                if index.get(key, c.slug) != c.slug:
                    msg = f"commodity name {name!r} maps to two pulses"
                    raise ValueError(msg)
                index[key] = c.slug
        return index

    def slug_for_name(self, name: str) -> str:
        try:
            return self.name_index()[squash(name)]
        except KeyError:
            raise UnknownCommodityError(name) from None
