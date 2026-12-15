"""Configuração multiplataforma e contrato de caminhos da automação de vagas."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

WORKSPACE_ROOT: Path = Path(__file__).resolve().parent.parent.parent
DEFAULT_DATA_DIR_NAME = ".automacao_vagas"


def _resolve_path(raw_path: str | Path) -> Path:
    """Expande variáveis de ambiente, '~' e resolve para caminho absoluto."""
    cleaned = str(raw_path).strip()
    expanded_vars = os.path.expandvars(cleaned)
    return Path(expanded_vars).expanduser().resolve()


def _parse_blocklist(raw_value: str | None) -> tuple[str, ...]:
    """Converte lista separada por vírgula em tupla normalizada."""
    if not raw_value:
        return ()
    items = [item.strip() for item in raw_value.split(",")]
    return tuple(item for item in items if item)


@dataclass(frozen=True)
class AppConfig:
    """Configuração imutável da automação unificada de busca de vagas."""

    workspace_root: Path
    data_dir: Path
    seen_jobs_path: Path
    tracker_path: Path
    watchlist_path: Path
    radar_path: Path
    crm_path: Path
    daily_metrics_path: Path
    reports_dir: Path

    # Constantes de domínio e regras invioláveis de honestidade
    min_glassdoor_rating: float = 3.0
    max_listing_days: int = 14
    fit_strong_threshold: int = 75
    fit_borderline_threshold: int = 65
    min_salary_clt: int = 7000
    max_tech_years: int = 6
    aws_years: int = 0
    company_block_list: tuple[str, ...] = ()

    def ensure_directories(self) -> None:
        """Garante a existência dos diretórios de dados locais, relatórios e arquivos sobrescritos."""
        directories = {
            self.data_dir,
            self.reports_dir,
            self.seen_jobs_path.parent,
            self.tracker_path.parent,
            self.watchlist_path.parent,
            self.radar_path.parent,
            self.crm_path.parent,
            self.daily_metrics_path.parent,
        }
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)


def load_config(
    data_dir: str | Path | None = None,
    workspace_root: str | Path | None = None,
    reports_dir: str | Path | None = None,
) -> AppConfig:
    """Carrega a configuração com precedência: arg explícito > env var > padrão."""
    if workspace_root is not None and str(workspace_root).strip():
        resolved_workspace = _resolve_path(workspace_root)
    else:
        resolved_workspace = WORKSPACE_ROOT

    if data_dir is not None and str(data_dir).strip():
        resolved_data_dir = _resolve_path(data_dir)
        data_dir_explicit = True
    else:
        env_data_dir = os.environ.get("AUTOMACAO_VAGAS_DATA_DIR", "").strip()
        if env_data_dir:
            resolved_data_dir = _resolve_path(env_data_dir)
            data_dir_explicit = True
        else:
            resolved_data_dir = (Path.home() / DEFAULT_DATA_DIR_NAME).resolve()
            data_dir_explicit = False

    def _file_path(env_var: str, default_name: str) -> Path:
        override = os.environ.get(env_var, "").strip()
        if override:
            return _resolve_path(override)
        return resolved_data_dir / default_name

    if reports_dir is not None and str(reports_dir).strip():
        resolved_reports_dir = _resolve_path(reports_dir)
    else:
        reports_override = os.environ.get("AUTOMACAO_VAGAS_REPORTS_DIR", "").strip()
        if reports_override:
            resolved_reports_dir = _resolve_path(reports_override)
        elif data_dir_explicit:
            resolved_reports_dir = resolved_data_dir / "relatorios"
        else:
            resolved_reports_dir = resolved_workspace / "relatorios"

    env_blocklist = _parse_blocklist(os.environ.get("AUTOMACAO_VAGAS_BLOCKLIST"))
    file_blocklist: list[str] = []
    blocklist_file = resolved_data_dir / "company_block_list.json"
    if blocklist_file.exists() and blocklist_file.is_file():
        try:
            raw_bl = json.loads(blocklist_file.read_text(encoding="utf-8"))
            if isinstance(raw_bl, dict):
                raw_items = raw_bl.get("blocked", [])
            elif isinstance(raw_bl, list):
                raw_items = raw_bl
            else:
                raw_items = []
            if isinstance(raw_items, list):
                file_blocklist = [
                    str(item).strip()
                    for item in raw_items
                    if item is not None and str(item).strip()
                ]
        except (OSError, json.JSONDecodeError):
            file_blocklist = []

    merged_blocklist: list[str] = []
    seen_bl: set[str] = set()
    for item in (*env_blocklist, *file_blocklist):
        key = item.lower()
        if key not in seen_bl:
            seen_bl.add(key)
            merged_blocklist.append(item)
    blocklist = tuple(merged_blocklist)

    return AppConfig(
        workspace_root=resolved_workspace,
        data_dir=resolved_data_dir,
        seen_jobs_path=_file_path("AUTOMACAO_VAGAS_SEEN_PATH", "seen_jobs.json"),
        tracker_path=_file_path("AUTOMACAO_VAGAS_TRACKER_PATH", "job_search_tracker.csv"),
        watchlist_path=_file_path("AUTOMACAO_VAGAS_WATCHLIST_PATH", "company_watchlist.json"),
        radar_path=_file_path("AUTOMACAO_VAGAS_RADAR_PATH", "radar_candidates.json"),
        crm_path=_file_path("AUTOMACAO_VAGAS_CRM_PATH", "crm_events.json"),
        daily_metrics_path=_file_path("AUTOMACAO_VAGAS_DAILY_METRICS_PATH", "daily.jsonl"),
        reports_dir=resolved_reports_dir,
        company_block_list=blocklist,
    )
