"""Abstrações base, limitador de taxa e cliente HTTP padrão para provedores."""

from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from ..models import JobPosting

HttpFetcher = Callable[[str, dict[str, str] | None, float], tuple[int, str]]

DEFAULT_USER_AGENT = "AutomacaoVagasBR/1.0 (+https://github.com/antoniocleber)"
_LOCAL_OFFLINE_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_offline_mode() -> bool:
    """Retorna True quando AUTOMACAO_VAGAS_OFFLINE está ativo."""
    return os.environ.get("AUTOMACAO_VAGAS_OFFLINE", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def default_http_fetcher(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, str]:
    """Executa requisição HTTP GET via stdlib urllib retornando (status, corpo)."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"Esquema de URL não permitido ou inválido: '{url}'.")

    if _is_offline_mode():
        host = (parsed.hostname or "").strip().lower()
        if host not in _LOCAL_OFFLINE_HOSTS:
            raise RuntimeError(
                f"Modo offline ativo (AUTOMACAO_VAGAS_OFFLINE): bloqueada requisição externa para '{host or url}'."
            )

    req_headers: dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
    if headers:
        req_headers.update(headers)

    try:
        request = urllib.request.Request(url, headers=req_headers, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            raw_bytes = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                body = raw_bytes.decode(charset, errors="replace")
            except LookupError:
                body = raw_bytes.decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            raw_bytes = exc.read()
            body = raw_bytes.decode("utf-8", errors="replace")
        except Exception:
            body = str(exc)
        return int(exc.code), body
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return 0, f"Erro de conexão: {exc}"


class PlatformRateLimiter:
    """Limitador de taxa thread-safe por plataforma com relógio e sleeper injetáveis."""

    def __init__(
        self,
        min_interval_seconds: float = 1.0,
        per_platform_intervals: dict[str, float] | None = None,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self._default_interval = max(0.0, float(min_interval_seconds))
        self._per_platform: dict[str, float] = {
            k.strip().lower(): max(0.0, float(v))
            for k, v in (per_platform_intervals or {}).items()
        }
        self._clock: Callable[[], float] = clock or time.monotonic
        self._sleeper: Callable[[float], None] = sleeper or time.sleep
        self._lock = threading.Lock()
        self._last_call: dict[str, float] = {}

    def interval_for(self, platform: str) -> float:
        """Retorna o intervalo mínimo em segundos configurado para a plataforma."""
        key = (platform or "default").strip().lower()
        return self._per_platform.get(key, self._default_interval)

    def wait(self, platform: str) -> float:
        """Reserva o próximo slot sob lock e aguarda fora do lock se necessário."""
        key = (platform or "default").strip().lower()
        interval = self.interval_for(key)
        wait_time = 0.0
        with self._lock:
            now = float(self._clock())
            last = self._last_call.get(key)
            if last is not None and interval > 0.0:
                target = last + interval
                if target > now:
                    wait_time = target - now
                    self._last_call[key] = target
                else:
                    self._last_call[key] = now
            else:
                self._last_call[key] = now
        if wait_time > 0.0:
            self._sleeper(wait_time)
        return wait_time


class JobProvider(ABC):
    """Classe base abstrata para provedores de vagas."""

    source_name: str = "generic"

    def __init__(
        self,
        rate_limiter: PlatformRateLimiter | None = None,
        fetcher: HttpFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.rate_limiter = rate_limiter or PlatformRateLimiter(min_interval_seconds=0.0)
        self.fetcher: HttpFetcher = fetcher or default_http_fetcher
        self.timeout = float(timeout)

    def _get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        """Executa GET respeitando o limitador de taxa da plataforma."""
        if self.rate_limiter is not None:
            self.rate_limiter.wait(self.source_name)
        return self.fetcher(url, headers, self.timeout)

    @abstractmethod
    def fetch_jobs(self, **kwargs: Any) -> list[JobPosting]:
        """Coleta vagas do provedor e retorna lista de JobPosting."""
