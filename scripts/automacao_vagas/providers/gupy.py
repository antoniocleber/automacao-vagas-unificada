"""Provedor público para a API de busca da Gupy Brasil."""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any
from urllib.parse import quote

from ..models import JobPosting
from .base import HttpFetcher, JobProvider, PlatformRateLimiter

DEFAULT_GUPY_API_URL = "https://portal.api.gupy.io/api/v1/jobs"


def _strip_html(raw_html: str) -> str:
    """Remove tags HTML/scripts e normaliza espaços em descrições."""
    if not raw_html:
        return ""
    text = html.unescape(raw_html)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _format_gupy_location(city: str, state: str, country: str) -> str:
    """Formata localidade da Gupy sem componentes vazios."""
    parts = [p.strip() for p in (city, state, country) if p and p.strip()]
    return ", ".join(parts)


def _map_gupy_employment(raw_type: str) -> str:
    """Mapeia tipo de contratação da Gupy para formato legível."""
    cleaned = (raw_type or "").strip().lower()
    if cleaned in {"vacancy_type_effective", "clt"}:
        return "CLT"
    if cleaned in {"vacancy_type_internship", "internship"}:
        return "Estágio"
    if cleaned in {"vacancy_type_associate", "pj"}:
        return "PJ"
    return raw_type or ""


class GupyProvider(JobProvider):
    """Provedor para a API pública de vagas da Gupy."""

    source_name = "gupy"

    def __init__(
        self,
        base_url: str | None = None,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, fetcher=fetcher, timeout=timeout)
        resolved = (
            base_url.strip()
            if base_url is not None and base_url.strip()
            else os.environ.get("AUTOMACAO_VAGAS_GUPY_API_URL", "").strip() or DEFAULT_GUPY_API_URL
        )
        self.base_url = resolved.rstrip("/")

    def fetch_jobs(
        self,
        query: str = "Java",
        limit: int = 20,
        offset: int = 0,
        **_: Any,
    ) -> list[JobPosting]:
        """Consulta a API pública da Gupy e retorna lista de JobPosting."""
        url = (
            f"{self.base_url}?jobName={quote(query)}"
            f"&limit={int(limit)}&offset={int(offset)}"
        )
        status, body = self._get(url, headers={"Accept": "application/json"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []

        raw_jobs = (payload.get("data") or []) if isinstance(payload, dict) else []
        if not isinstance(raw_jobs, list):
            return []

        postings: list[JobPosting] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            title = str(item.get("name") or "").strip()
            if not title:
                continue
            workplace_type = str(item.get("workplaceType") or "").strip().lower()
            if not workplace_type and item.get("isRemoteWork"):
                workplace_type = "remote"
            location = _format_gupy_location(
                str(item.get("city") or ""),
                str(item.get("state") or ""),
                str(item.get("country") or ""),
            )
            postings.append(
                JobPosting(
                    id=str(item.get("id") or ""),
                    title=title,
                    company=str(item.get("careerPageName") or "").strip(),
                    url=str(item.get("jobUrl") or "").strip(),
                    source=self.source_name,
                    location=location,
                    remote_type=workplace_type,
                    employment_type=_map_gupy_employment(str(item.get("type") or "")),
                    published_at=str(item.get("publishedDate") or "").strip(),
                    description=_strip_html(str(item.get("description") or "")),
                    raw=item,
                )
            )
        return postings
