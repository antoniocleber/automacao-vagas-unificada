"""Helpers opaque-box (stdlib apenas) para testes E2E da automacao de vagas."""

from __future__ import annotations

import csv
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
CLI_PATH = ROOT_DIR / "scripts" / "automacao_vagas_cli.py"
WORKSPACE_CLI_PATH = ROOT_DIR / "scripts" / "workspace_cli.py"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

TRACKER_COLUMNS = [
    "id",
    "company",
    "title",
    "url",
    "source",
    "fit",
    "status",
    "applied_date",
    "salary_info",
    "notes",
]

SEEN_ENTRY_KEYS = {
    "title",
    "company",
    "url",
    "first_seen",
    "fit",
    "status",
    "glassdoor",
    "reason",
    "source",
}

TRAVESSAO_CHAR = "\u2014"


def fixture_path(name: str) -> Path:
    path = FIXTURES_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"Fixture nao encontrada: {path}")
    return path


def load_fixture_text(name: str) -> str:
    return fixture_path(name).read_text(encoding="utf-8")


def load_fixture_json(name: str) -> Any:
    return json.loads(load_fixture_text(name))


class _MockRequestHandler(http.server.BaseHTTPRequestHandler):
    server_version = "LocalMockApiServer/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Silencia logs no stderr durante execucao do unittest
        return

    def _dispatch(self, method: str) -> None:
        srv: LocalMockApiServer = self.server  # type: ignore[assignment]
        clean_path = self.path.split("?", 1)[0]
        srv.record_request(method, self.path, clean_path)

        handler = srv.routes.get(clean_path)
        if handler is None:
            for prefix, prefix_handler in srv.prefix_routes.items():
                if clean_path.startswith(prefix):
                    handler = prefix_handler
                    break

        if handler is None:
            self.send_response(404)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(b'{"error": "not found"}')
            return

        if callable(handler):
            status, content_type, body = handler(self.path, method)
        else:
            status, content_type, body = handler

        if isinstance(body, str):
            body_bytes = body.replace("__BASE_URL__", srv.base_url).encode("utf-8")
        else:
            body_bytes = body

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(body_bytes)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")


class LocalMockApiServer(http.server.ThreadingHTTPServer):
    """Servidor HTTP local efemero (127.0.0.1:0) para mocks offline de ATS, Gupy, HN e liveness."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _MockRequestHandler)
        self.routes: dict[str, Any] = {}
        self.prefix_routes: dict[str, Any] = {}
        self.requests_log: list[dict[str, str]] = []
        self._log_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        try:
            self._install_default_routes()
        except Exception:
            self.server_close()
            raise

    def record_request(self, method: str, path: str, clean_path: str) -> None:
        with self._log_lock:
            self.requests_log.append({"method": method, "path": path, "clean_path": clean_path})

    def get_requests_log(self) -> list[dict[str, str]]:
        with self._log_lock:
            return list(self.requests_log)

    @property
    def base_url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"

    def _install_default_routes(self) -> None:
        self.add_route("/greenhouse/acme-br/jobs", 200, "application/json; charset=utf-8", load_fixture_text("ats_greenhouse.json"))
        self.add_route("/lever/betapay/postings", 200, "application/json; charset=utf-8", load_fixture_text("ats_lever.json"))
        self.add_route("/ashby/cloudbr/jobs", 200, "application/json; charset=utf-8", load_fixture_text("ats_ashby.json"))
        self.add_route("/workable/deltatech/jobs.xml", 200, "application/xml; charset=utf-8", load_fixture_text("ats_workable.xml"))
        self.add_route("/gupy/api/v1/jobs", 200, "application/json; charset=utf-8", load_fixture_text("gupy_jobs.json"))
        self.add_route("/hn/api/v1/search", 200, "application/json; charset=utf-8", load_fixture_text("hn_algolia.json"))

        self.add_prefix_route(
            "/jobs/active/",
            200,
            "text/html; charset=utf-8",
            "<html><body><h1>Vaga Ativa Backend Java</h1><p>Inscricoes abertas.</p></body></html>",
        )
        self.add_prefix_route("/jobs/expired/404/", 404, "text/html; charset=utf-8", "<html><body>404 Not Found</body></html>")
        self.add_prefix_route("/jobs/expired/410/", 410, "text/html; charset=utf-8", "<html><body>410 Gone</body></html>")
        self.add_prefix_route("/jobs/ratelimit/", 429, "application/json; charset=utf-8", '{"error": "Too Many Requests"}')
        self.add_prefix_route("/job-listing/", 200, "text/html; charset=utf-8", self._handle_job_listing)

    @staticmethod
    def _handle_job_listing(path: str, method: str) -> tuple[int, str, str]:
        lower = path.lower()
        if "expired/404" in lower or "jl=9009404" in lower or "joblistingid=9009404" in lower:
            return 404, "text/html; charset=utf-8", "<html><body>404 Not Found</body></html>"
        if "expired/410" in lower or "jl=9009410" in lower or "joblistingid=9009410" in lower:
            return 410, "text/html; charset=utf-8", "<html><body>410 Gone</body></html>"
        return 200, "text/html; charset=utf-8", "<html><body><h1>Vaga Ativa Glassdoor Mock</h1><p>Inscricoes abertas.</p></body></html>"

    def add_route(self, path: str, status: int, content_type: str, body: str | bytes | Callable[..., Any]) -> None:
        self.routes[path] = body if callable(body) else (status, content_type, body)

    def add_prefix_route(self, prefix: str, status: int, content_type: str, body: str | bytes | Callable[..., Any]) -> None:
        self.prefix_routes[prefix] = body if callable(body) else (status, content_type, body)

    def __enter__(self) -> "LocalMockApiServer":
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown()
        self.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3)


class TempDataWorkspace:
    """Diretorio de dados temporario e isolado para testes E2E (--data-dir)."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="e2e_vagas_")
        try:
            self.root = Path(self._tmp.name)
            self.seen_path = self.root / "seen_jobs.json"
            self.tracker_path = self.root / "job_search_tracker.csv"
            self.watchlist_path = self.root / "company_watchlist.json"
            self.radar_path = self.root / "radar_candidates.json"
            self.blocklist_path = self.root / "company_block_list.json"
            self.reports_dir = self.root / "relatorios"
            self.cache_dir = self.root / "cache"

            self.reports_dir.mkdir(parents=True, exist_ok=True)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self.write_seen({"seen": {}})
            self.write_tracker([])
            self.write_watchlist([])
            self.write_radar([])
            self.write_blocklist([])
        except Exception:
            self._tmp.cleanup()
            raise

    def write_seen(self, payload: dict[str, Any]) -> None:
        self.seen_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def read_seen(self) -> dict[str, Any]:
        return json.loads(self.seen_path.read_text(encoding="utf-8"))

    def write_tracker(self, rows: list[dict[str, Any]]) -> None:
        with self.tracker_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRACKER_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow({col: row.get(col, "") for col in TRACKER_COLUMNS})

    def read_tracker(self) -> list[dict[str, str]]:
        with self.tracker_path.open("r", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def write_watchlist(self, companies: list[dict[str, Any]]) -> None:
        self.watchlist_path.write_text(
            json.dumps({"companies": companies}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def write_radar(self, candidates: list[dict[str, Any]]) -> None:
        self.radar_path.write_text(
            json.dumps({"candidates": candidates}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def write_blocklist(self, blocked: list[str]) -> None:
        self.blocklist_path.write_text(
            json.dumps({"blocked": blocked}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def configure_mock_watchlist(self, base_url: str) -> None:
        self.write_watchlist(
            [
                {
                    "name": "Acme Brasil",
                    "ats": "greenhouse",
                    "slug": "acme-br",
                    "api_url": f"{base_url}/greenhouse/acme-br/jobs",
                    "glassdoor": 4.2,
                },
                {
                    "name": "BetaPay",
                    "ats": "lever",
                    "slug": "betapay",
                    "api_url": f"{base_url}/lever/betapay/postings",
                    "glassdoor": 3.8,
                },
                {
                    "name": "CloudBR",
                    "ats": "ashby",
                    "slug": "cloudbr",
                    "api_url": f"{base_url}/ashby/cloudbr/jobs",
                    "glassdoor": 4.0,
                },
                {
                    "name": "DeltaTech",
                    "ats": "workable",
                    "slug": "deltatech",
                    "api_url": f"{base_url}/workable/deltatech/jobs.xml",
                    "glassdoor": 3.5,
                },
            ]
        )

    def copy_fixture(self, fixture_name: str, dest_name: str | None = None) -> Path:
        target = self.root / (dest_name or fixture_name)
        shutil.copyfile(fixture_path(fixture_name), target)
        return target

    def prepare_gmail_fixture(self, fixture_name: str, base_url: str, dest_name: str | None = None) -> Path:
        target = self.root / (dest_name or fixture_name)
        content = load_fixture_text(fixture_name).replace("__BASE_URL__", base_url)
        target.write_text(content, encoding="utf-8")
        return target

    def cleanup(self) -> None:
        self._tmp.cleanup()

    def __enter__(self) -> "TempDataWorkspace":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()


def build_mock_env(base_url: str | None = None, data_dir: Path | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["AUTOMACAO_VAGAS_OFFLINE"] = "1"
    env["AUTOMACAO_VAGAS_DISABLE_GMAIL_OAUTH"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    if data_dir is not None:
        env["AUTOMACAO_VAGAS_DATA_DIR"] = str(data_dir)
    if base_url is not None:
        env["AUTOMACAO_VAGAS_GUPY_API_URL"] = f"{base_url}/gupy/api/v1/jobs"
        env["AUTOMACAO_VAGAS_HN_API_URL"] = f"{base_url}/hn/api/v1/search"
        env["AUTOMACAO_VAGAS_GREENHOUSE_BASE_URL"] = f"{base_url}/greenhouse"
        env["AUTOMACAO_VAGAS_LEVER_BASE_URL"] = f"{base_url}/lever"
        env["AUTOMACAO_VAGAS_ASHBY_BASE_URL"] = f"{base_url}/ashby"
        env["AUTOMACAO_VAGAS_WORKABLE_BASE_URL"] = f"{base_url}/workable"
    if extra:
        env.update(extra)
    return env


def run_cli(
    args: list[str],
    *,
    data_dir: Path | None = None,
    use_env_data_dir: bool = False,
    mock_base_url: str | None = None,
    env_overrides: dict[str, str] | None = None,
    cwd: Path | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    if not CLI_PATH.exists():
        raise AssertionError(f"CLI nao encontrado em {CLI_PATH}. Implementacao M4 pendente.")

    cmd = [sys.executable, str(CLI_PATH)]
    if data_dir is not None and not use_env_data_dir:
        cmd.extend(["--data-dir", str(data_dir)])
    cmd.extend(args)

    env = build_mock_env(base_url=mock_base_url, data_dir=data_dir, extra=env_overrides)
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def parse_json_from_output(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        raise ValueError("Saida vazia ao tentar extrair JSON.")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", stripped, flags=re.S)
        if not match:
            raise ValueError(f"Nenhum JSON valido encontrado na saida:\n{stripped[:500]}")
        return json.loads(match.group(1))


def assert_zero_travessao(text: str, context: str = "texto") -> None:
    if TRAVESSAO_CHAR in text:
        raise AssertionError(f"Travessao (U+2014) proibido detectado em {context}.")


def is_valid_seen_key(key: str) -> bool:
    if not key or not isinstance(key, str):
        return False
    if key.isdigit():
        return True
    if "||" in key and key == key.lower():
        company, title = key.split("||", 1)
        return bool(company.strip()) and bool(title.strip())
    return False


def assert_seen_jobs_contract(seen_path: Path) -> dict[str, Any]:
    if not seen_path.exists():
        raise AssertionError(f"Arquivo seen_jobs.json ausente: {seen_path}")
    data = json.loads(seen_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "seen" not in data or not isinstance(data["seen"], dict):
        raise AssertionError(f"Estrutura invalida em seen_jobs.json: esperado dict com chave 'seen'.")
    for key, entry in data["seen"].items():
        if not is_valid_seen_key(key):
            raise AssertionError(
                f"Chave invalida em seen_jobs.json: '{key}'. Esperado jobListingId numerico ou 'company||title' em lowercase."
            )
        if not isinstance(entry, dict):
            raise AssertionError(f"Entrada '{key}' em seen_jobs.json deve ser dict.")
        missing = SEEN_ENTRY_KEYS - set(entry.keys())
        if missing:
            raise AssertionError(f"Entrada '{key}' em seen_jobs.json sem chaves obrigatorias: {sorted(missing)}")
    return data


def assert_tracker_csv_contract(tracker_path: Path) -> list[dict[str, str]]:
    if not tracker_path.exists():
        raise AssertionError(f"Arquivo job_search_tracker.csv ausente: {tracker_path}")
    with tracker_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != TRACKER_COLUMNS:
            raise AssertionError(
                f"Cabecalho invalido em job_search_tracker.csv: {reader.fieldnames} != {TRACKER_COLUMNS}"
            )
        return list(reader)


def assert_daily_jsonl_contract(root: Path) -> list[dict[str, Any]]:
    jsonl_files = list(root.rglob("daily.jsonl"))
    if not jsonl_files:
        raise AssertionError(f"Arquivo daily.jsonl nao encontrado em {root}")
    lines = [ln for ln in jsonl_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise AssertionError(f"Arquivo daily.jsonl vazio em {jsonl_files[0]}")
    return [json.loads(ln) for ln in lines]


def assert_report_ptbr_and_clean(
    report_path: Path,
    expected_companies: list[str] | None = None,
    excluded_terms: list[str] | None = None,
) -> str:
    if not report_path.exists():
        raise AssertionError(f"Relatorio nao gerado em {report_path}")
    text = report_path.read_text(encoding="utf-8")
    if len(text.strip()) <= 20:
        raise AssertionError(f"Relatorio muito curto ou vazio em {report_path}")
    assert_zero_travessao(text, str(report_path.name))
    lower = text.lower()
    ptbr_markers = ("vaga", "vagas", "relatorio", "relatório", "resumo", "empresa", "candidat", "nenhuma")
    if not any(marker in lower for marker in ptbr_markers):
        raise AssertionError(f"Relatorio sem marcadores claros de PT-BR em {report_path}")
    if expected_companies:
        for company in expected_companies:
            if company not in text:
                raise AssertionError(f"Empresa esperada '{company}' ausente no relatorio {report_path}")
    if excluded_terms:
        for term in excluded_terms:
            if term in text:
                raise AssertionError(f"Termo excluido '{term}' encontrado no relatorio {report_path}")
    return text
