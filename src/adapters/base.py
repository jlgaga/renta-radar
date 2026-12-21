"""Declaration adapter protocol. Modelo 100 (ES IRPF) is the first implementation."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class FilingHeader:
    tax_year: int
    filing_type: str  # e.g. "original" | "complementaria"


@dataclass(frozen=True)
class CasillaRecord:
    casilla: str
    raw_label: str
    value: Decimal
    page: int
    section: str
    extraction_confidence: float


@dataclass(frozen=True)
class Resolution:
    """Outcome of mapping a user alias/casilla to a concrete casilla for one year."""

    status: str  # ok | not_found | ambiguous
    casillas: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReconcileRule:
    name: str
    kind: str  # "sum_equals" | "lte"
    lhs: tuple[str, ...]  # alias names (resolved year-aware)
    rhs: tuple[str, ...]
    rhs_sign: tuple[int, ...] = ()  # optional +1/-1 per rhs term (default all +1)
    tolerance: Decimal = Decimal("0.01")
    description: str = ""


@dataclass(frozen=True)
class RateSpec:
    name: str
    numerator: tuple[str, ...]
    denominator: tuple[str, ...]
    description: str = ""


@dataclass
class ParsedFiling:
    header: FilingHeader
    records: list[CasillaRecord] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # repeated boxes with differing values
    unmatched: int = 0  # amounts left out because no single box could be assigned


@runtime_checkable
class DeclarationAdapter(Protocol):
    name: str

    def detect_header(self, first_page_text: str, later_pages: Sequence[str] = ()) -> FilingHeader | None: ...

    def parse(self, pages: list[str], positions: Callable[[], list[Any]] | None = None) -> ParsedFiling | None: ...

    def resolve(self, alias_or_casilla: str, year: int) -> Resolution: ...

    def remap(self, casilla: str, year: int) -> Resolution | None: ...

    def reconcile_rules(self) -> list[ReconcileRule]: ...

    def rate_specs(self) -> list[RateSpec]: ...

    def net_loss_fallbacks(self) -> dict[str, tuple[str, str]]: ...

    def net_loss_box(self, alias: str, year: int) -> str | None: ...

    def casilla_label(self, casilla: str) -> str: ...
    def unit(self, casilla: str, year: int) -> str: ...
    def expand(self, alias: str) -> list[str]: ...
    def official_name(self, casilla: str, year: int) -> str: ...
    def search_names(self, text: str, year: int) -> list[tuple[str, str]]: ...
