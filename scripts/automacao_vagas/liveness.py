"""Verificação leve de disponibilidade (liveness) de URLs de vagas sem uso de LLM."""

from __future__ import annotations

import html
from urllib.parse import urlparse

from .models import LivenessResult
from .providers.base import HttpFetcher, default_http_fetcher

_CLOSED_PHRASES_PT = (
    "vaga encerrada",
    "vaga expirada",
    "vaga preenchida",
    "processo seletivo encerrado",
    "não está mais disponível",
    "nao esta mais disponivel",
    "vaga pausada",
    "candidaturas encerradas",
    "esta vaga não aceita mais candidaturas",
    "esta vaga nao aceita mais candidaturas",
)

_CLOSED_PHRASES_EN = (
    "job is no longer available",
    "this job is no longer available",
    "position has been filled",
    "this job has expired",
    "no longer accepting applications",
    "job not found",
    "listing has closed",
    "this position is closed",
)


def _is_valid_http_url(url: str) -> bool:
    """Valida se a URL possui esquema http/https, hostname válido e sem caracteres de controle."""
    if not url or not url.strip():
        return False
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)


def check_liveness(
    url: str,
    timeout: float = 8.0,
    fetcher: HttpFetcher | None = None,
) -> LivenessResult:
    """Verifica se uma vaga ainda está ativa via HTTP sem consumir tokens."""
    cleaned_url = (url or "").strip()
    if not _is_valid_http_url(cleaned_url):
        return LivenessResult(
            url=cleaned_url,
            alive=False,
            status_code=None,
            reason="URL inválida ou vazia.",
            unverified=False,
        )

    http_get = fetcher or default_http_fetcher
    try:
        status_code, body = http_get(cleaned_url, None, float(timeout))
    except Exception as exc:
        return LivenessResult(
            url=cleaned_url,
            alive=True,
            status_code=None,
            reason=f"Erro transitório de conexão ao verificar vaga: {exc}",
            unverified=True,
        )

    if status_code <= 0:
        return LivenessResult(
            url=cleaned_url,
            alive=True,
            status_code=None,
            reason=body or "Erro transitório de conexão ao verificar vaga.",
            unverified=True,
        )

    if status_code in (404, 410):
        return LivenessResult(
            url=cleaned_url,
            alive=False,
            status_code=status_code,
            reason=f"Vaga encerrada ou removida (HTTP {status_code}).",
            unverified=False,
        )

    if status_code in (403, 429):
        return LivenessResult(
            url=cleaned_url,
            alive=True,
            status_code=status_code,
            reason=(
                f"Bloqueio anti-bot ou limite de requisições (HTTP {status_code}); "
                "disponibilidade não verificada."
            ),
            unverified=True,
        )

    if 200 <= status_code < 400:
        body_low = html.unescape(body or "").lower()
        for phrase in (*_CLOSED_PHRASES_PT, *_CLOSED_PHRASES_EN):
            if phrase in body_low:
                return LivenessResult(
                    url=cleaned_url,
                    alive=False,
                    status_code=status_code,
                    reason=f"Texto indica vaga encerrada: '{phrase}'.",
                    unverified=False,
                )
        return LivenessResult(
            url=cleaned_url,
            alive=True,
            status_code=status_code,
            reason="Vaga ativa.",
            unverified=False,
        )

    if status_code >= 500:
        return LivenessResult(
            url=cleaned_url,
            alive=True,
            status_code=status_code,
            reason=f"Erro temporário no servidor (HTTP {status_code}); não verificada.",
            unverified=True,
        )

    return LivenessResult(
        url=cleaned_url,
        alive=False,
        status_code=status_code,
        reason=f"Resposta HTTP inesperada ({status_code}).",
        unverified=False,
    )
