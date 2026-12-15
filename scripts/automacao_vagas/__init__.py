"""Pacote principal da automação unificada de busca de vagas."""

from __future__ import annotations

from .ats_check import AtsCheckResult, check_ats_readability, extract_text_from_pdf
from .config import AppConfig, load_config
from .crm import (
    add_crm_contact,
    add_crm_event,
    add_question_entry,
    build_upskill_report,
    list_crm_contacts,
    list_crm_events,
    list_question_bank,
    load_crm_data,
    save_crm_data,
)
from .fact_check import FactCheckResult, FactViolation, verify_cv_facts
from .filters import evaluate_eligibility, filter_jobs
from .liveness import check_liveness
from .models import (
    CrmEvent,
    EvaluationResult,
    FilterResult,
    JobPosting,
    LivenessResult,
    RadarCandidate,
)
from .reporting import generate_daily_report
from .scoring import score_job, score_jobs
from .state import (
    atomic_write_text,
    file_lock,
    load_radar_candidates,
    load_seen_jobs,
    load_tracker_rows,
    load_watchlist,
    recover_state,
    save_radar_candidates,
    save_seen_jobs,
    save_tracker_rows,
    save_watchlist,
    upsert_radar_candidates,
    upsert_seen_jobs,
    upsert_tracker_row,
)

__version__ = "0.2.0"

__all__ = [
    "AppConfig",
    "AtsCheckResult",
    "CrmEvent",
    "EvaluationResult",
    "FactCheckResult",
    "FactViolation",
    "FilterResult",
    "JobPosting",
    "LivenessResult",
    "RadarCandidate",
    "__version__",
    "add_crm_contact",
    "add_crm_event",
    "add_question_entry",
    "atomic_write_text",
    "build_upskill_report",
    "check_ats_readability",
    "check_liveness",
    "evaluate_eligibility",
    "extract_text_from_pdf",
    "file_lock",
    "filter_jobs",
    "generate_daily_report",
    "list_crm_contacts",
    "list_crm_events",
    "list_question_bank",
    "load_config",
    "load_crm_data",
    "load_radar_candidates",
    "load_seen_jobs",
    "load_tracker_rows",
    "load_watchlist",
    "recover_state",
    "save_crm_data",
    "save_radar_candidates",
    "save_seen_jobs",
    "save_tracker_rows",
    "save_watchlist",
    "score_job",
    "score_jobs",
    "upsert_radar_candidates",
    "upsert_seen_jobs",
    "upsert_tracker_row",
    "verify_cv_facts",
]
