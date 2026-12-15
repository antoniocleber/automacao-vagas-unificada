"""Gerador de relatório diário Markdown e telemetria JSONL da automação de vagas."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, load_config
from .models import EvaluationResult, FilterResult, JobPosting, LivenessResult
from .scoring import score_job
from .state import atomic_write_text, file_lock


def _sanitize_no_em_dash(text: str) -> str:
    """Remove qualquer travessão (U+2014) mantendo a legibilidade em PT-BR."""
    return (text or "").replace("\u2014", ", ")


def _escape_md_cell(value: str) -> str:
    """Escapa pipes e quebras de linha para células de tabela Markdown."""
    cleaned = (
        _sanitize_no_em_dash(value)
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
        .strip()
    )
    return cleaned


def _norm_company(text: str) -> str:
    """Normaliza nome de empresa para comparação sem acentos e espaços extras."""
    normalized = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _sanitize_url(url: str) -> str:
    """Remove caracteres inválidos de URLs antes de inserir em links Markdown."""
    return (
        (url or "")
        .replace("\u2014", "")
        .replace("|", "")
        .replace("\r", "")
        .replace("\n", "")
        .strip()
        .replace(" ", "%20")
        .replace("(", "%28")
        .replace(")", "%29")
    )


def _format_liveness_status(liveness: LivenessResult | None) -> str:
    """Formata status de liveness em texto curto PT-BR."""
    if liveness is None:
        return "não verificado"
    if not liveness.alive:
        return f"indisponível ({liveness.status_code or 'erro'})"
    if liveness.unverified:
        return "ativa (não verificada)"
    return "ativa"


def generate_daily_report(
    jobs: Sequence[JobPosting],
    evaluations: Sequence[EvaluationResult] | None = None,
    filter_results: Sequence[FilterResult] | None = None,
    liveness_results: Sequence[LivenessResult] | None = None,
    dedup_skipped: int = 0,
    config: AppConfig | None = None,
    report_date: date | None = None,
    limitations: Sequence[str] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Gera o relatório diário em Markdown e registra métricas append-only em daily.jsonl."""
    cfg = config or load_config()
    cfg.ensure_directories()

    if isinstance(report_date, datetime):
        target_date = report_date.date()
    else:
        target_date = report_date or date.today()
    date_iso = target_date.isoformat()
    date_br = target_date.strftime("%d/%m/%Y")

    eval_by_dedup: dict[str, EvaluationResult] = {}
    eval_by_id: dict[str, EvaluationResult] = {}
    if evaluations is not None:
        for ev in evaluations:
            if ev.dedup_key:
                eval_by_dedup[ev.dedup_key] = ev
            if ev.job_id:
                eval_by_id[ev.job_id] = ev

    filter_by_dedup: dict[str, FilterResult] = {}
    filter_by_id: dict[str, FilterResult] = {}
    if filter_results is not None:
        for fr in filter_results:
            if fr.dedup_key:
                filter_by_dedup[fr.dedup_key] = fr
            if fr.job_id:
                filter_by_id[fr.job_id] = fr

    liveness_by_url: dict[str, LivenessResult] = {
        lr.url: lr for lr in (liveness_results or []) if lr.url
    }

    qualified: list[tuple[JobPosting, EvaluationResult, LivenessResult | None]] = []
    discarded_liveness: list[tuple[JobPosting, str]] = []
    discarded_filtered: list[tuple[JobPosting, str]] = []

    for job in jobs:
        key = job.dedup_key()
        ev = eval_by_dedup.get(key) or eval_by_id.get(job.id)
        fr = filter_by_dedup.get(key) or filter_by_id.get(job.id)
        lr = liveness_by_url.get(job.url)

        comp_norm = _norm_company(job.company)
        is_blocked_company = any(
            _norm_company(bl) and _norm_company(bl) in comp_norm
            for bl in cfg.company_block_list
        )
        if is_blocked_company:
            discarded_filtered.append((job, "Empresa na lista de bloqueio."))
            continue

        if fr is not None and not fr.passed:
            main_reason = fr.reasons[0] if fr.reasons else "Reprovado nos pré-filtros eliminatórios."
            discarded_filtered.append((job, main_reason))
            continue

        if lr is not None and not lr.alive:
            discarded_liveness.append((job, f"Link indisponível ({lr.reason or lr.status_code or '404'})."))
            continue

        if ev is None:
            ev = score_job(job, config=cfg, reference_date=target_date)

        if not ev.eligible or ev.tier == "descarte":
            main_reason = ev.reasons[0] if ev.reasons else (ev.notes or "Abaixo do limiar de fit.")
            discarded_filtered.append((job, main_reason))
            continue

        qualified.append((job, ev, lr))

    qualified.sort(key=lambda item: (-item[1].fit_score, item[0].company.lower(), item[0].title.lower()))

    total_discarded = len(discarded_liveness) + len(discarded_filtered)
    strong_count = sum(1 for _, ev, _ in qualified if ev.tier == "forte")
    borderline_count = sum(1 for _, ev, _ in qualified if ev.tier == "borderline")

    lines: list[str] = [
        "---",
        f'title: "Relatório Unificado de Busca de Vagas: {date_br}"',
        "type: relatorio",
        "status: concluido",
        f"created: {date_iso}",
        f"updated: {date_iso}",
        'project: "2026-12-automacao-vagas-unificada"',
        "tags: [relatorio, vagas, automacao-unificada]",
        "---",
        "",
        f"# Relatório Unificado de Busca de Vagas: {date_br}",
        "",
        "## Resumo Quantitativo",
        "",
        f"- **Data de referência:** {date_br}",
        f"- **Vagas analisadas nesta execução:** {len(jobs)}",
        f"- **Vagas ignoradas por deduplicação:** {dedup_skipped}",
        f"- **Vagas qualificadas:** {len(qualified)} ({strong_count} forte, {borderline_count} borderline)",
        f"- **Vagas descartadas:** {total_discarded}",
        "",
        "## Vagas Qualificadas",
        "",
    ]

    if qualified:
        lines.extend(
            [
                "| Fit | Tier | Empresa | Cargo | Fonte | Modalidade / Local | Liveness | Link |",
                "| :---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for job, ev, lr in qualified:
            loc = job.location or job.remote_type or "não informado"
            live_str = _format_liveness_status(lr)
            safe_url = _sanitize_url(job.url)
            link_str = f"[Abrir]({safe_url})" if safe_url else "sem URL"
            lines.append(
                f"| {ev.fit_score}% | {_escape_md_cell(ev.tier)} | {_escape_md_cell(job.company)} | "
                f"{_escape_md_cell(job.title)} | {_escape_md_cell(job.source)} | "
                f"{_escape_md_cell(loc)} | {_escape_md_cell(live_str)} | {link_str} |"
            )
    else:
        lines.append("Nenhuma vaga qualificada nesta execução.")

    lines.extend(["", "## Vagas Descartadas", ""])
    if discarded_liveness or discarded_filtered:
        if discarded_liveness:
            lines.extend(
                [
                    "| Empresa | Cargo | Fonte | Motivo principal |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            for job, reason in discarded_liveness:
                lines.append(
                    f"| {_escape_md_cell(job.company)} | {_escape_md_cell(job.title)} | "
                    f"{_escape_md_cell(job.source)} | {_escape_md_cell(reason)} |"
                )
        if discarded_filtered:
            summary_counts: dict[tuple[str, str], int] = {}
            for job, reason in discarded_filtered:
                clean_reason = reason
                if "lista de bloqueio" in clean_reason.lower() or (
                    job.company and _norm_company(job.company) in _norm_company(clean_reason)
                ):
                    clean_reason = "Empresa na lista de bloqueio."
                key_sr = (job.source or "desconhecida", _sanitize_no_em_dash(clean_reason))
                summary_counts[key_sr] = summary_counts.get(key_sr, 0) + 1
            if discarded_liveness:
                lines.append("")
            lines.append("### Resumo de descartes por triagem e fit (nomes omitidos)")
            lines.append("")
            for (src_name, rsn), cnt in sorted(summary_counts.items()):
                vaga_lbl = "vaga" if cnt == 1 else "vagas"
                lines.append(f"- **{_escape_md_cell(src_name)}** ({cnt} {vaga_lbl}): {_escape_md_cell(rsn)}")
    else:
        lines.append("Nenhuma vaga descartada nesta execução.")

    lines.extend(["", "## Limitações e Próximos Passos", ""])
    if limitations:
        for item in limitations:
            clean_lim = _sanitize_no_em_dash(str(item)).replace("\r", " ").replace("\n", " ").strip()
            lines.append(f"- {clean_lim}")
    else:
        lines.append("- Nenhuma limitação técnica crítica registrada nesta execução.")
    lines.append(
        "- **Gate de aprovação humana obrigatório:** nenhuma candidatura, envio de formulário "
        "ou mensagem externa deve ser executada sem aprovação explícita do usuário."
    )

    markdown = _sanitize_no_em_dash("\n".join(lines) + "\n")
    assert "\u2014" not in markdown, "Travessão detectado no relatório gerado."

    report_path = cfg.reports_dir / f"{date_iso}-automacao-vagas.md"
    with file_lock(report_path):
        atomic_write_text(report_path, markdown, backup=True)

    metrics: dict[str, Any] = {
        "date": date_iso,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "report_path": str(report_path),
        "total_jobs": len(jobs),
        "dedup_skipped": dedup_skipped,
        "qualified_count": len(qualified),
        "strong_count": strong_count,
        "borderline_count": borderline_count,
        "discarded_count": total_discarded,
    }

    metrics_line = json.dumps(metrics, ensure_ascii=False) + "\n"
    with file_lock(cfg.daily_metrics_path):
        cfg.daily_metrics_path.parent.mkdir(parents=True, exist_ok=True)
        needs_leading_newline = False
        if cfg.daily_metrics_path.exists() and cfg.daily_metrics_path.stat().st_size > 0:
            with cfg.daily_metrics_path.open("rb") as rf:
                rf.seek(-1, os.SEEK_END)
                needs_leading_newline = rf.read(1) != b"\n"
        with cfg.daily_metrics_path.open("a", encoding="utf-8") as f:
            if needs_leading_newline:
                f.write("\n")
            f.write(metrics_line)
            f.flush()
            os.fsync(f.fileno())

    return report_path, metrics
