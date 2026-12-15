"""Modelos de dados centrais da automação unificada de busca de vagas."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

_JOB_LISTING_ID_RE = re.compile(r"(?:jobListingId=|jl=)(\d+)", re.IGNORECASE)


def _normalize_text(value: str) -> str:
    """Normaliza espaços e caixa para deduplicação consistente."""
    return re.sub(r"\s+", " ", value or "").strip().lower()


@dataclass
class JobPosting:
    """Representa uma vaga coletada de qualquer provedor ou alerta."""

    id: str
    title: str
    company: str
    url: str
    source: str
    location: str = ""
    remote_type: str = ""
    employment_type: str = ""
    salary_raw: str = ""
    salary_min: int | None = None
    salary_max: int | None = None
    glassdoor_rating: float | None = None
    age_days: int | None = None
    published_at: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def dedup_key(self) -> str:
        """Retorna chave de deduplicação: jobListingId numérico ou 'empresa||titulo'."""
        for candidate in (self.id, self.url):
            if candidate:
                match = _JOB_LISTING_ID_RE.search(str(candidate))
                if match:
                    return match.group(1)

        if self.raw:
            for key in ("jobListingId", "job_id"):
                raw_val = str(self.raw.get(key, "")).strip()
                if raw_val.isdigit():
                    return raw_val
            for key in ("url", "href"):
                raw_url = str(self.raw.get(key, ""))
                match = _JOB_LISTING_ID_RE.search(raw_url)
                if match:
                    return match.group(1)

        cleaned_id = (self.id or "").strip()
        if cleaned_id.isdigit() and "glassdoor" in (self.source or "").lower():
            return cleaned_id

        company_norm = _normalize_text(self.company)
        title_norm = _normalize_text(self.title)
        return f"{company_norm}||{title_norm}"

    def to_dict(self) -> dict[str, Any]:
        """Serializa a vaga para dicionário compatível com JSON."""
        data = asdict(self)
        data["dedup_key"] = self.dedup_key()
        return data


@dataclass
class LivenessResult:
    """Resultado da verificação de disponibilidade (liveness) de uma vaga."""

    url: str
    alive: bool
    status_code: int | None = None
    reason: str = ""
    unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serializa o resultado de liveness para dicionário."""
        return asdict(self)


@dataclass
class FilterResult:
    """Resultado da avaliação de elegibilidade pelas regras permanentes."""

    passed: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    job_id: str = ""
    dedup_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializa o resultado do filtro para dicionário."""
        return asdict(self)


@dataclass
class EvaluationResult:
    """Resultado da avaliação de fit e aderência técnica de uma vaga."""

    job_id: str
    dedup_key: str = ""
    fit_score: int = 0
    tier: str = ""
    eligible: bool = True
    reasons: list[str] = field(default_factory=list)
    persona_scores: dict[str, int] = field(default_factory=dict)
    notes: str = ""
    deal_breakers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializa o resultado da avaliação para dicionário."""
        data = asdict(self)
        data["score"] = self.fit_score
        data["fit"] = self.fit_score
        return data


@dataclass
class CrmEvent:
    """Evento de acompanhamento no funil de candidaturas (CRM local)."""

    event_id: str
    job_id: str
    company: str
    event_type: str
    timestamp: str
    status: str = ""
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serializa o evento de CRM para dicionário."""
        return asdict(self)


@dataclass
class RadarCandidate:
    """Empresa candidata descoberta para monitoramento na watchlist."""

    company: str
    source: str
    url: str = ""
    stack_evidence: list[str] = field(default_factory=list)
    geography: str = ""
    glassdoor_rating: float | None = None
    ats_type: str = ""
    ats_slug: str = ""
    notes: str = ""
    discovered_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializa a empresa candidata para dicionário."""
        return asdict(self)
