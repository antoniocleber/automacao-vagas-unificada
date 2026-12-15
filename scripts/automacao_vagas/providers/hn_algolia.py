"""Provedor para busca de vagas e empresas via Hacker News Algolia API."""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any
from urllib.parse import quote

DEFAULT_HN_API_URL = "https://hn.algolia.com/api/v1/search"

from ..models import JobPosting, RadarCandidate
from .base import HttpFetcher, JobProvider, PlatformRateLimiter

_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_STACK_KEYWORDS = (
    "java",
    "spring boot",
    "spring",
    "groovy",
    "grails",
    "postgresql",
    "kafka",
    "rabbitmq",
    "docker",
    "kubernetes",
    "node.js",
    "rust",
    "go",
    "python",
)


def _clean_comment_text(raw_text: str) -> str:
    """Remove tags HTML/scripts de comentários do Hacker News."""
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _parse_hn_header(text: str, fallback_author: str) -> dict[str, str]:
    """Extrai empresa, localidade, cargo e URL de comentário estruturado por '|'."""
    first_line = text.splitlines()[0] if text else ""
    parts = [p.strip() for p in first_line.split("|") if p.strip()]
    company = parts[0] if len(parts) >= 1 else fallback_author
    location = parts[1] if len(parts) >= 2 else ""
    title = parts[2] if len(parts) >= 3 else (parts[1] if len(parts) == 2 else "Engenheiro de Software")

    url_match = _URL_RE.search(text)
    url = url_match.group(0).rstrip(".,;:") if url_match else ""
    if not url:
        apply_match = re.search(r"apply\s+at\s+(\S+)", text, flags=re.IGNORECASE)
        if apply_match:
            url = apply_match.group(1).rstrip(".,;:")

    return {
        "company": company,
        "location": location,
        "title": title,
        "url": url,
    }


def _infer_remote_type(location: str, text: str) -> str:
    """Infere modalidade remota/presencial a partir do texto do comentário."""
    combined = f"{location} {text}".lower()
    if "remote" in combined or "remoto" in combined:
        return "remote"
    if "hybrid" in combined or "híbrido" in combined or "hibrido" in combined:
        return "hybrid"
    if "onsite" in combined or "presencial" in combined:
        return "onsite"
    return ""


def _extract_stack_evidence(text: str) -> list[str]:
    """Identifica palavras-chave de stack técnica presentes no texto com fronteira de palavra."""
    low = text.lower()
    found: list[str] = []
    for kw in _STACK_KEYWORDS:
        if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", low):
            found.append(kw)
    return found


class HnAlgoliaProvider(JobProvider):
    """Provedor para consultas na API pública hn.algolia.com/api/v1/search."""

    source_name = "hn_algolia"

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
            else os.environ.get("AUTOMACAO_VAGAS_HN_API_URL", "").strip() or DEFAULT_HN_API_URL
        )
        self.base_url = resolved.rstrip("/")

    def _query_hits(
        self,
        query: str,
        tags: str,
        hits_per_page: int,
    ) -> list[dict[str, Any]]:
        url = (
            f"{self.base_url}?query={quote(query)}"
            f"&tags={quote(tags)}&hitsPerPage={int(hits_per_page)}"
        )
        status, body = self._get(url, headers={"Accept": "application/json"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []
        hits = (payload.get("hits") or []) if isinstance(payload, dict) else []
        return [h for h in hits if isinstance(h, dict)]

    def fetch_jobs(
        self,
        query: str = "Java",
        tags: str = "comment",
        hits_per_page: int = 50,
        **_: Any,
    ) -> list[JobPosting]:
        """Busca vagas em threads do Hacker News e retorna lista de JobPosting."""
        hits = self._query_hits(query=query, tags=tags, hits_per_page=hits_per_page)
        postings: list[JobPosting] = []
        for hit in hits:
            raw_text = str(hit.get("comment_text") or hit.get("story_text") or "")
            cleaned = _clean_comment_text(raw_text)
            if not cleaned:
                continue
            author = str(hit.get("author") or "").strip()
            parsed = _parse_hn_header(cleaned, author)
            object_id = str(hit.get("objectID") or "").strip()
            fallback_url = (
                f"https://news.ycombinator.com/item?id={object_id}" if object_id else ""
            )
            emp_type = "CLT/PJ" if "clt" in cleaned.lower() else ""

            postings.append(
                JobPosting(
                    id=object_id,
                    title=parsed["title"],
                    company=parsed["company"],
                    url=parsed["url"] or fallback_url,
                    source=self.source_name,
                    location=parsed["location"],
                    remote_type=_infer_remote_type(parsed["location"], cleaned),
                    employment_type=emp_type,
                    published_at=str(hit.get("created_at") or "").strip(),
                    description=cleaned,
                    tags=_extract_stack_evidence(cleaned),
                    raw=hit,
                )
            )
        return postings

    def fetch_radar_candidates(
        self,
        query: str = "Java",
        tags: str = "comment",
        hits_per_page: int = 50,
    ) -> list[RadarCandidate]:
        """Extrai empresas candidatas para radar a partir de hits do HN Algolia."""
        hits = self._query_hits(query=query, tags=tags, hits_per_page=hits_per_page)
        candidates: list[RadarCandidate] = []
        for hit in hits:
            raw_text = str(hit.get("comment_text") or hit.get("story_text") or "")
            cleaned = _clean_comment_text(raw_text)
            if not cleaned:
                continue
            author = str(hit.get("author") or "").strip()
            parsed = _parse_hn_header(cleaned, author)
            object_id = str(hit.get("objectID") or "").strip()
            fallback_url = (
                f"https://news.ycombinator.com/item?id={object_id}" if object_id else ""
            )
            candidates.append(
                RadarCandidate(
                    company=parsed["company"],
                    source=self.source_name,
                    url=parsed["url"] or fallback_url,
                    stack_evidence=_extract_stack_evidence(cleaned),
                    geography=parsed["location"],
                    notes=cleaned[:240],
                    discovered_at=str(hit.get("created_at") or "").strip(),
                )
            )
        return candidates
