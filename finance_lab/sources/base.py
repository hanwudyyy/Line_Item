"""Shared types for data-source adapters."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any


class SourceError(RuntimeError):
    """Structured failure from a data source (network, rate limit, missing data)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {'code': self.code, 'message': str(self), 'details': self.details}


@dataclass
class FieldValue:
    """One canonical field value for one company-year, with where it came from."""

    value: Decimal | None
    state: str  # reported | reported_zero | not_separately_reported | missing
    concept: str | None = None  # source tag actually used, or a derivation formula
    accn: str | None = None  # filing accession number
    form: str | None = None
    filed: str | None = None
    period_end: str | None = None
    note: str | None = None

    def provenance(self) -> dict[str, Any]:
        d = asdict(self)
        d['value'] = None if self.value is None else str(self.value)
        return {k: v for k, v in d.items() if v is not None}


@dataclass
class CompanyYear:
    code: str
    name: str
    year: int
    period_end: str
    accn: str
    fields: dict[str, FieldValue] = field(default_factory=dict)
    filed: str | None = None
