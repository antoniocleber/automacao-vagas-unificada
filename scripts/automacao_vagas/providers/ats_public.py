"""Provedores públicos sem autenticação para ATS (Greenhouse, Lever, Ashby, Workable)."""

from __future__ import annotations

import html
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from ..models import JobPosting
from .base import HttpFetcher, JobProvider, PlatformRateLimiter

DEFAULT_GREENHOUSE_BASE_URL = "https://boards-api.greenhouse.io/v1/boards"
DEFAULT_LEVER_BASE_URL = "https://api.lever.co/v0/postings"
DEFAULT_ASHBY_BASE_URL = "https://api.ashbyhq.com/posting-api/job-board"
DEFAULT_WORKABLE_BASE_URL = "https://apply.workable.com/api/v1/widget/accounts"


def _resolve_base_url(explicit: str | None, env_var: str, default_url: str) -> str:
    if explicit is not None and explicit.strip():
        return explicit.strip().rstrip("/")
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return env_val.rstrip("/")
    return default_url.rstrip("/")


def _strip_html(raw_html: str) -> str:
    """Remove tags HTML/scripts e normaliza espaços em descrições."""
    if not raw_html:
        return ""
    text = html.unescape(raw_html)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _infer_remote_type(location: str, title: str = "", workplace_type: str = "") -> str:
    """Infere modalidade de trabalho a partir de localidade, título e tipo."""
    wt = (workplace_type or "").strip().lower()
    if wt in {"remote", "hybrid", "onsite"}:
        return wt
    combined = f"{location} {title}".lower()
    if "remot" in combined or "home office" in combined:
        return "remote"
    if "híbrido" in combined or "hibrido" in combined or "hybrid" in combined:
        return "hybrid"
    if location.strip():
        return "onsite"
    return ""


def _epoch_ms_to_iso(value: Any) -> str:
    """Converte timestamp em milissegundos (epoch) para ISO-8601 UTC."""
    try:
        ms = int(value)
        dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _xml_child_text(parent: ET.Element, child_name: str) -> str:
    """Retorna o texto do primeiro filho com o nome local informado (com ou sem namespace)."""
    for child in parent:
        local = child.tag.split("}")[-1]
        if local == child_name:
            return (child.text or "").strip()
    return ""


class GreenhouseProvider(JobProvider):
    """Provedor para quadros públicos do Greenhouse (boards-api.greenhouse.io)."""

    source_name = "greenhouse"

    def __init__(
        self,
        board_token: str,
        company_name: str = "",
        base_url: str | None = None,
        api_url: str | None = None,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, fetcher=fetcher, timeout=timeout)
        self.board_token = board_token.strip()
        self.company_name = company_name.strip() or self.board_token
        self.base_url = _resolve_base_url(
            base_url,
            "AUTOMACAO_VAGAS_GREENHOUSE_BASE_URL",
            DEFAULT_GREENHOUSE_BASE_URL,
        )
        self.api_url = (api_url or "").strip()

    def fetch_jobs(self, **_: Any) -> list[JobPosting]:
        """Consulta a API pública do Greenhouse e retorna lista de JobPosting."""
        if not self.board_token and not self.api_url:
            return []
        url = self.api_url or f"{self.base_url}/{quote(self.board_token)}/jobs?content=true"
        status, body = self._get(url, headers={"Accept": "application/json"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []

        raw_jobs = (payload.get("jobs") or []) if isinstance(payload, dict) else []
        postings: list[JobPosting] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            loc_obj = item.get("location")
            location = (
                (loc_obj.get("name") or "") if isinstance(loc_obj, dict) else (loc_obj or "")
            )
            location = str(location).strip()
            title = str(item.get("title") or "").strip()
            job_url = str(item.get("absolute_url") or "").strip()
            if not title:
                continue
            postings.append(
                JobPosting(
                    id=str(item.get("id") or ""),
                    title=title,
                    company=self.company_name,
                    url=job_url,
                    source=self.source_name,
                    location=location,
                    remote_type=_infer_remote_type(location, title),
                    published_at=str(item.get("updated_at") or ""),
                    description=_strip_html(str(item.get("content") or "")),
                    raw=item,
                )
            )
        return postings


class LeverProvider(JobProvider):
    """Provedor para quadros públicos do Lever (api.lever.co/v0/postings)."""

    source_name = "lever"

    def __init__(
        self,
        company_slug: str,
        company_name: str = "",
        base_url: str | None = None,
        api_url: str | None = None,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, fetcher=fetcher, timeout=timeout)
        self.company_slug = company_slug.strip()
        self.company_name = company_name.strip() or self.company_slug
        self.base_url = _resolve_base_url(
            base_url,
            "AUTOMACAO_VAGAS_LEVER_BASE_URL",
            DEFAULT_LEVER_BASE_URL,
        )
        self.api_url = (api_url or "").strip()

    def fetch_jobs(self, **_: Any) -> list[JobPosting]:
        """Consulta a API pública do Lever e retorna lista de JobPosting."""
        if not self.company_slug and not self.api_url:
            return []
        url = self.api_url or f"{self.base_url}/{quote(self.company_slug)}?mode=json"
        status, body = self._get(url, headers={"Accept": "application/json"})
        if (
            status == 404
            and not self.api_url
            and self.base_url != DEFAULT_LEVER_BASE_URL
            and self.company_slug
        ):
            alt_url = f"{self.base_url}/{quote(self.company_slug)}/postings?mode=json"
            status, body = self._get(alt_url, headers={"Accept": "application/json"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []

        if not isinstance(payload, list):
            return []

        postings: list[JobPosting] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            categories = item.get("categories") or {}
            if not isinstance(categories, dict):
                categories = {}
            location = str(categories.get("location") or "").strip()
            commitment = str(categories.get("commitment") or "").strip()
            title = str(item.get("text") or "").strip()
            job_url = str(item.get("hostedUrl") or "").strip()
            if not title:
                continue
            description = str(
                item.get("descriptionPlain")
                or _strip_html(str(item.get("description") or ""))
            ).strip()
            postings.append(
                JobPosting(
                    id=str(item.get("id") or ""),
                    title=title,
                    company=self.company_name,
                    url=job_url,
                    source=self.source_name,
                    location=location,
                    remote_type=_infer_remote_type(location, title),
                    employment_type=commitment,
                    published_at=_epoch_ms_to_iso(item.get("createdAt")),
                    description=description,
                    raw=item,
                )
            )
        return postings


class AshbyProvider(JobProvider):
    """Provedor para quadros públicos do Ashby (api.ashbyhq.com)."""

    source_name = "ashby"

    def __init__(
        self,
        board_name: str,
        company_name: str = "",
        base_url: str | None = None,
        api_url: str | None = None,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, fetcher=fetcher, timeout=timeout)
        self.board_name = board_name.strip()
        self.company_name = company_name.strip() or self.board_name
        self.base_url = _resolve_base_url(
            base_url,
            "AUTOMACAO_VAGAS_ASHBY_BASE_URL",
            DEFAULT_ASHBY_BASE_URL,
        )
        self.api_url = (api_url or "").strip()

    def fetch_jobs(self, **_: Any) -> list[JobPosting]:
        """Consulta a API pública do Ashby e retorna lista de JobPosting."""
        if not self.board_name and not self.api_url:
            return []
        url = self.api_url or f"{self.base_url}/{quote(self.board_name)}"
        status, body = self._get(url, headers={"Accept": "application/json"})
        if (
            status == 404
            and not self.api_url
            and self.base_url != DEFAULT_ASHBY_BASE_URL
            and self.board_name
        ):
            alt_url = f"{self.base_url}/{quote(self.board_name)}/jobs"
            status, body = self._get(alt_url, headers={"Accept": "application/json"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return []

        raw_jobs = (payload.get("jobs") or []) if isinstance(payload, dict) else []
        postings: list[JobPosting] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            location = str(item.get("location") or "").strip()
            description = str(
                item.get("descriptionPlain")
                or _strip_html(str(item.get("descriptionHtml") or ""))
            ).strip()
            postings.append(
                JobPosting(
                    id=str(item.get("id") or ""),
                    title=title,
                    company=self.company_name,
                    url=str(item.get("jobUrl") or "").strip(),
                    source=self.source_name,
                    location=location,
                    remote_type=_infer_remote_type(location, title),
                    employment_type=str(item.get("employmentType") or "").strip(),
                    published_at=str(item.get("publishedAt") or "").strip(),
                    description=description,
                    raw=item,
                )
            )
        return postings


class WorkableXmlProvider(JobProvider):
    """Provedor para feed XML público do Workable."""

    source_name = "workable"

    def __init__(
        self,
        account_slug: str,
        company_name: str = "",
        base_url: str | None = None,
        api_url: str | None = None,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, fetcher=fetcher, timeout=timeout)
        self.account_slug = account_slug.strip()
        self.company_name = company_name.strip() or self.account_slug
        self.base_url = _resolve_base_url(
            base_url,
            "AUTOMACAO_VAGAS_WORKABLE_BASE_URL",
            DEFAULT_WORKABLE_BASE_URL,
        )
        self.api_url = (api_url or "").strip()

    def fetch_jobs(self, **_: Any) -> list[JobPosting]:
        """Consulta o feed XML do Workable e retorna lista de JobPosting."""
        if not self.account_slug and not self.api_url:
            return []
        url = self.api_url or f"{self.base_url}/{quote(self.account_slug)}?format=xml"
        status, body = self._get(url, headers={"Accept": "application/xml, text/xml"})
        if (
            status == 404
            and not self.api_url
            and self.base_url != DEFAULT_WORKABLE_BASE_URL
            and self.account_slug
        ):
            alt_url = f"{self.base_url}/{quote(self.account_slug)}/jobs.xml"
            status, body = self._get(alt_url, headers={"Accept": "application/xml, text/xml"})
        if status < 200 or status >= 300 or not body:
            return []
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return []

        postings: list[JobPosting] = []
        for elem in root.iter():
            if elem.tag.split("}")[-1] != "job":
                continue
            title = _xml_child_text(elem, "title")
            if not title:
                continue
            job_id = _xml_child_text(elem, "id")
            job_url = _xml_child_text(elem, "url")
            location = _xml_child_text(elem, "location")
            workplace_type = _xml_child_text(elem, "workplace_type")
            published_at = _xml_child_text(elem, "published_at")
            description = _strip_html(_xml_child_text(elem, "description"))

            postings.append(
                JobPosting(
                    id=job_id or f"workable-{len(postings) + 1}",
                    title=title,
                    company=self.company_name,
                    url=job_url,
                    source=self.source_name,
                    location=location,
                    remote_type=_infer_remote_type(location, title, workplace_type),
                    published_at=published_at,
                    description=description,
                    raw={
                        "id": job_id,
                        "title": title,
                        "url": job_url,
                        "location": location,
                        "workplace_type": workplace_type,
                        "published_at": published_at,
                    },
                )
            )
        return postings


def scan_ats_watchlist(
    watchlist: list[dict[str, Any]],
    rate_limiter: PlatformRateLimiter | None = None,
    fetcher: HttpFetcher | None = None,
    timeout: float = 10.0,
) -> list[JobPosting]:
    """Varre uma lista de empresas da watchlist nos respectivos provedores ATS."""
    limiter = rate_limiter or PlatformRateLimiter(min_interval_seconds=0.5)
    results: list[JobPosting] = []

    for entry in watchlist:
        if not isinstance(entry, dict):
            continue
        ats_type = str(entry.get("ats") or entry.get("ats_type") or "").strip().lower()
        company = str(entry.get("company") or entry.get("name") or "").strip()
        slug = str(
            entry.get("slug")
            or entry.get("ats_slug")
            or entry.get("board_token")
            or entry.get("board_name")
            or entry.get("account_slug")
            or ""
        ).strip()
        api_url = str(entry.get("api_url") or "").strip() or None
        if not ats_type or (not slug and not api_url):
            continue

        provider: JobProvider | None = None
        if ats_type == "greenhouse":
            provider = GreenhouseProvider(
                board_token=slug,
                company_name=company,
                api_url=api_url,
                rate_limiter=limiter,
                fetcher=fetcher,
                timeout=timeout,
            )
        elif ats_type == "lever":
            provider = LeverProvider(
                company_slug=slug,
                company_name=company,
                api_url=api_url,
                rate_limiter=limiter,
                fetcher=fetcher,
                timeout=timeout,
            )
        elif ats_type == "ashby":
            provider = AshbyProvider(
                board_name=slug,
                company_name=company,
                api_url=api_url,
                rate_limiter=limiter,
                fetcher=fetcher,
                timeout=timeout,
            )
        elif ats_type == "workable":
            provider = WorkableXmlProvider(
                account_slug=slug,
                company_name=company,
                api_url=api_url,
                rate_limiter=limiter,
                fetcher=fetcher,
                timeout=timeout,
            )

        if provider is None:
            continue

        try:
            results.extend(provider.fetch_jobs())
        except Exception:
            # Falha isolada de uma empresa não deve interromper a varredura das demais
            continue

    return results
