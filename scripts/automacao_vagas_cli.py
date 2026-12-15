#!/usr/bin/env python3
"""CLI unificado da automação de busca de vagas (entry point único)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

# Garante saída UTF-8 em terminais Windows/Linux
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.ats_check import check_ats_readability  # noqa: E402
from scripts.automacao_vagas.config import AppConfig, load_config  # noqa: E402
from scripts.automacao_vagas.crm import (  # noqa: E402
    add_crm_contact,
    add_crm_event,
    add_question_entry,
    build_upskill_report,
    list_crm_contacts,
    list_crm_events,
    list_question_bank,
)
from scripts.automacao_vagas.fact_check import verify_cv_facts  # noqa: E402
from scripts.automacao_vagas.filters import filter_jobs  # noqa: E402
from scripts.automacao_vagas.liveness import check_liveness  # noqa: E402
from scripts.automacao_vagas.models import (  # noqa: E402
    EvaluationResult,
    FilterResult,
    JobPosting,
    LivenessResult,
)
from scripts.automacao_vagas.providers import (  # noqa: E402
    GupyProvider,
    HnAlgoliaProvider,
    PlatformRateLimiter,
    parse_raw_dump,
    parse_raw_dump_to_postings,
    scan_ats_watchlist,
)
from scripts.automacao_vagas.providers.glassdoor_gmail import load_tracker_companies  # noqa: E402
from scripts.automacao_vagas.reporting import generate_daily_report  # noqa: E402
from scripts.automacao_vagas.scoring import score_job, score_jobs  # noqa: E402
from scripts.automacao_vagas.state import (  # noqa: E402
    load_seen_jobs,
    load_watchlist,
    recover_state,
    upsert_radar_candidates,
    upsert_seen_jobs,
)

VALID_SOURCES = frozenset({"ats", "gupy", "hn"})


def _clean_text(text: str) -> str:
    """Remove qualquer travessão (U+2014) mantendo texto limpo em PT-BR."""
    return (text or "").replace("\u2014", ", ")


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _print_error(message: str, use_json: bool = False) -> None:
    cleaned = _clean_text(message)
    if use_json:
        _print_json({"ok": False, "error": cleaned})
    else:
        print(f"Erro: {cleaned}", file=sys.stderr)


def _parse_sources(raw_sources: str) -> list[str]:
    parts = [s.strip().lower() for s in (raw_sources or "").split(",") if s.strip()]
    if not parts:
        raise ValueError("Nenhuma fonte informada em --sources.")
    invalid = [s for s in parts if s not in VALID_SOURCES]
    if invalid:
        raise ValueError(
            f"Fonte(s) inválida(s): {', '.join(invalid)}. Opções válidas: ats, gupy, hn."
        )
    seen: set[str] = set()
    ordered: list[str] = []
    for s in parts:
        if s not in seen:
            seen.add(s)
            ordered.append(s)
    return ordered


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _job_from_dict(data: dict[str, Any]) -> JobPosting:
    title = str(data.get("title") or "").strip()
    company = str(data.get("company") or "").strip()
    if not title or not company:
        raise ValueError("Campos obrigatórios 'title' e 'company' ausentes na vaga.")

    def _opt_int(val: Any) -> int | None:
        if val is None or val == "":
            return None
        return int(val)

    def _opt_float(val: Any) -> float | None:
        if val is None or val == "":
            return None
        return float(val)

    raw_glassdoor = data.get("glassdoor_rating")
    if raw_glassdoor is None:
        raw_glassdoor = data.get("glassdoor")

    raw_tags = data.get("tags")
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []

    return JobPosting(
        id=str(data.get("id") or data.get("job_id") or ""),
        title=title,
        company=company,
        url=str(data.get("url") or "").strip(),
        source=str(data.get("source") or "manual").strip(),
        location=str(data.get("location") or "").strip(),
        remote_type=str(data.get("remote_type") or data.get("work_model") or "").strip(),
        employment_type=str(
            data.get("employment_type") or data.get("contract_type") or data.get("contract") or ""
        ).strip(),
        salary_raw=str(data.get("salary_raw") or "").strip(),
        salary_min=_opt_int(data.get("salary_min")),
        salary_max=_opt_int(data.get("salary_max")),
        glassdoor_rating=_opt_float(raw_glassdoor),
        age_days=_opt_int(data.get("age_days")),
        published_at=str(data.get("published_at") or "").strip(),
        description=str(data.get("description") or "").strip(),
        tags=tags,
        raw=dict(data),
    )


def _load_job_file(path_str: str) -> JobPosting:
    path = Path(path_str)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Arquivo de vaga não encontrado: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido em {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Estrutura inválida em {path}: esperado objeto JSON.")
    return _job_from_dict(payload)


def _collect_from_sources(
    sources: list[str],
    config: AppConfig,
    *,
    query: str = "Java",
    limit: int = 20,
    watchlist_override: Path | None = None,
) -> tuple[list[JobPosting], list[str]]:
    collected: list[JobPosting] = []
    limitations: list[str] = []
    rate_interval = 0.0 if _is_truthy_env("AUTOMACAO_VAGAS_OFFLINE") else 0.2
    limiter = PlatformRateLimiter(min_interval_seconds=rate_interval)

    for src in sources:
        try:
            if src == "ats":
                if watchlist_override is not None:
                    raw_wl = json.loads(watchlist_override.read_text(encoding="utf-8"))
                    if isinstance(raw_wl, list):
                        watchlist = [w for w in raw_wl if isinstance(w, dict)]
                    elif isinstance(raw_wl, dict) and isinstance(raw_wl.get("companies"), list):
                        watchlist = [w for w in raw_wl["companies"] if isinstance(w, dict)]
                    else:
                        raise ValueError("Estrutura inválida no arquivo de watchlist.")
                elif config.watchlist_path.exists():
                    watchlist = load_watchlist(config)
                else:
                    watchlist = []
                if watchlist:
                    collected.extend(scan_ats_watchlist(watchlist, rate_limiter=limiter))
            elif src == "gupy":
                collected.extend(
                    GupyProvider(rate_limiter=limiter).fetch_jobs(query=query, limit=limit)
                )
            elif src == "hn":
                collected.extend(
                    HnAlgoliaProvider(rate_limiter=limiter).fetch_jobs(
                        query=query, hits_per_page=limit
                    )
                )
        except Exception as exc:
            limitations.append(f"Fonte '{src}' indisponível na execução: {exc}")

    return collected, limitations


def _format_dry_run_report(
    jobs: list[JobPosting],
    evaluations: list[EvaluationResult],
    filter_results: list[FilterResult],
    liveness_results: list[LivenessResult],
    dedup_skipped: int,
    report_date: date,
    limitations: list[str],
) -> str:
    eval_by_key = {ev.dedup_key: ev for ev in evaluations if ev.dedup_key}
    filter_by_key = {fr.dedup_key: fr for fr in filter_results if fr.dedup_key}
    live_by_url = {lr.url: lr for lr in liveness_results if lr.url}

    qualified_count = 0
    discarded_count = 0
    for job in jobs:
        key = job.dedup_key()
        lr = live_by_url.get(job.url)
        fr = filter_by_key.get(key)
        ev = eval_by_key.get(key)
        if lr is not None and not lr.alive:
            discarded_count += 1
        elif fr is not None and not fr.passed:
            discarded_count += 1
        elif ev is None or not ev.eligible or ev.tier == "descarte":
            discarded_count += 1
        else:
            qualified_count += 1

    lines = [
        f"# Prévia Dry-Run de Busca de Vagas: {report_date.strftime('%d/%m/%Y')}",
        "",
        f"- **Vagas analisadas:** {len(jobs)}",
        f"- **Vagas ignoradas por deduplicação:** {dedup_skipped}",
        f"- **Vagas qualificadas:** {qualified_count}",
        f"- **Vagas descartadas:** {discarded_count}",
        "- **Modo:** dry-run (nenhum arquivo de estado foi alterado)",
    ]
    if limitations:
        lines.append("")
        lines.append("## Limitações")
        for item in limitations:
            lines.append(f"- {_clean_text(item)}")
    return _clean_text("\n".join(lines) + "\n")


def _cmd_run_daily(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    if args.limit is not None and args.limit < 0:
        _print_error("Valor de --limit não pode ser negativo.", use_json)
        return 1

    try:
        sources = _parse_sources(args.sources)
    except ValueError as exc:
        _print_error(str(exc), use_json)
        return 1

    target_date = date.today()
    if args.report_date:
        try:
            target_date = date.fromisoformat(args.report_date.strip())
        except ValueError:
            _print_error("Formato inválido para --report-date. Use AAAA-MM-DD.", use_json)
            return 1

    gmail_path: Path | None = None
    if args.gmail_input:
        gmail_path = Path(args.gmail_input)
        if not gmail_path.exists() or not gmail_path.is_file():
            _print_error(f"Arquivo Gmail não encontrado: {gmail_path}", use_json)
            return 1

    try:
        seen_jobs = load_seen_jobs(config)
    except Exception as exc:
        _print_error(
            f"Erro ao ler seen_jobs.json ({exc}). Execute 'recover' antes de prosseguir.",
            use_json,
        )
        return 1

    try:
        tracker_companies = load_tracker_companies(config.tracker_path)
    except Exception:
        tracker_companies = set()

    collected, limitations = _collect_from_sources(
        sources,
        config,
        query=args.query,
        limit=args.limit,
    )

    if gmail_path is not None:
        raw_html = gmail_path.read_text(encoding="utf-8", errors="replace")
        collected.extend(parse_raw_dump_to_postings(raw_html, include_seen=True))
    elif _is_truthy_env("AUTOMACAO_VAGAS_DISABLE_GMAIL_OAUTH"):
        limitations.append(
            "Leitura direta via Gmail OAuth desabilitada; apenas fontes configuradas e dumps locais foram processados."
        )

    new_jobs: list[JobPosting] = []
    batch_keys: set[str] = set()
    dedup_skipped = 0

    for job in collected:
        key = job.dedup_key()
        if key in seen_jobs or key in batch_keys:
            dedup_skipped += 1
            continue
        if job.source == "glassdoor_gmail":
            comp_low = (job.company or "").strip().lower()
            if any(tc and tc in comp_low for tc in tracker_companies):
                dedup_skipped += 1
                continue
        batch_keys.add(key)
        new_jobs.append(job)

    liveness_results: list[LivenessResult] = []
    if args.check_liveness:
        for job in new_jobs:
            if job.url:
                liveness_results.append(check_liveness(job.url))

    _, filter_results = filter_jobs(new_jobs, config=config, reference_date=target_date)
    evaluations = score_jobs(new_jobs, config=config, reference_date=target_date)

    live_by_url = {lr.url: lr for lr in liveness_results if lr.url}
    eval_by_key = {ev.dedup_key: ev for ev in evaluations if ev.dedup_key}
    filter_by_key = {fr.dedup_key: fr for fr in filter_results if fr.dedup_key}

    qualified_count = 0
    discarded_count = 0
    for job in new_jobs:
        key = job.dedup_key()
        lr = live_by_url.get(job.url)
        fr = filter_by_key.get(key)
        ev = eval_by_key.get(key)
        if (lr is not None and not lr.alive) or (fr is not None and not fr.passed) or (
            ev is None or not ev.eligible or ev.tier == "descarte"
        ):
            discarded_count += 1
        else:
            qualified_count += 1

    report_path_str = ""
    metrics: dict[str, Any] = {
        "date": target_date.isoformat(),
        "total_jobs": len(new_jobs),
        "dedup_skipped": dedup_skipped,
        "qualified_count": qualified_count,
        "discarded_count": discarded_count,
        "dry_run": bool(args.dry_run),
    }

    if not args.dry_run:
        config.ensure_directories()
        for job in new_jobs:
            key = job.dedup_key()
            lr = live_by_url.get(job.url)
            fr = filter_by_key.get(key)
            ev = eval_by_key.get(key)

            if lr is not None and not lr.alive:
                status = "expirada"
                fit = 0
                reason = lr.reason or f"HTTP {lr.status_code}"
            elif fr is not None and not fr.passed:
                status = "descartada"
                fit = 0
                reason = fr.reasons[0] if fr.reasons else "Reprovado nos filtros."
            elif ev is None or not ev.eligible or ev.tier == "descarte":
                status = "descartada"
                fit = ev.fit_score if ev else 0
                reason = (ev.reasons[0] if ev and ev.reasons else (ev.notes if ev else "Descarte."))
            else:
                status = "novo"
                fit = ev.fit_score
                reason = ev.reasons[0] if ev.reasons else ev.notes

            upsert_seen_jobs(
                config,
                [job],
                status=status,
                reason=_clean_text(reason),
                fit=fit,
            )

        report_path, gen_metrics = generate_daily_report(
            jobs=new_jobs,
            evaluations=evaluations,
            filter_results=filter_results,
            liveness_results=liveness_results,
            dedup_skipped=dedup_skipped,
            config=config,
            report_date=target_date,
            limitations=limitations,
        )
        report_path_str = str(report_path)
        metrics.update(gen_metrics)
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(report_path.read_text(encoding="utf-8"), encoding="utf-8")
            report_path_str = str(out_path)
    elif args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        preview = _format_dry_run_report(
            new_jobs,
            evaluations,
            filter_results,
            liveness_results,
            dedup_skipped,
            target_date,
            limitations,
        )
        out_path.write_text(preview, encoding="utf-8")
        report_path_str = str(out_path)

    result_payload = {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "report_path": report_path_str,
        "metrics": metrics,
        "limitations": [_clean_text(lim) for lim in limitations],
    }

    if use_json:
        _print_json(result_payload)
    else:
        print(
            _clean_text(
                f"Execução diária concluída ({'dry-run' if args.dry_run else 'persistido'}): "
                f"{len(new_jobs)} vaga(s) analisada(s), {dedup_skipped} ignorada(s) por deduplicação, "
                f"{qualified_count} qualificada(s), {discarded_count} descartada(s)."
            )
        )
        if report_path_str:
            print(f"Relatório gerado em: {report_path_str}")
    return 0


def _cmd_parse_gmail(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    input_path = Path(args.input)
    if not input_path.exists() or not input_path.is_file():
        _print_error(f"Arquivo de entrada não encontrado: {input_path}", use_json)
        return 1

    raw_html = input_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_raw_dump(raw_html, config.seen_jobs_path, config.tracker_path)
    postings = parse_raw_dump_to_postings(
        raw_html,
        seen_path=config.seen_jobs_path,
        tracker_path=config.tracker_path,
        include_seen=False,
    )
    accepted_postings, _ = filter_jobs(postings, config=config)
    eligible_ids = {str(p.id) for p in accepted_postings}
    eligible_jobs = [j for j in parsed["new_jobs"] if str(j.get("job_id", "")) in eligible_ids]

    if args.compact and not use_json:
        print(
            f"EMAILS={parsed['emails_read']} UNIQUE={parsed['unique_jobs']} NEW={parsed['new_jobs_count']}"
        )
        for job in parsed["new_jobs"]:
            print(
                _clean_text(
                    f"{job['job_id']} | {job['company']} | {job['rating']} | "
                    f"{job['title']} | {job['location']} | {job['salary']} | {job['age']}"
                )
            )
    else:
        _print_json({"ok": True, **parsed, "eligible_jobs": eligible_jobs})
    return 0


def _cmd_scan(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    if args.limit is not None and args.limit < 0:
        _print_error("Valor de --limit não pode ser negativo.", use_json)
        return 1

    try:
        sources = _parse_sources(args.sources)
    except ValueError as exc:
        _print_error(str(exc), use_json)
        return 1

    watchlist_override: Path | None = None
    if args.watchlist:
        watchlist_override = Path(args.watchlist)
        if not watchlist_override.exists() or not watchlist_override.is_file():
            _print_error(f"Arquivo de watchlist não encontrado: {watchlist_override}", use_json)
            return 1
        try:
            raw_wl = json.loads(watchlist_override.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            _print_error(f"JSON inválido na watchlist {watchlist_override}: {exc}", use_json)
            return 1
        if not isinstance(raw_wl, (list, dict)) or (
            isinstance(raw_wl, dict) and not isinstance(raw_wl.get("companies"), list)
        ):
            _print_error(
                f"Estrutura inválida na watchlist {watchlist_override}: esperado lista ou objeto com 'companies'.",
                use_json,
            )
            return 1

    jobs, limitations = _collect_from_sources(
        sources,
        config,
        query=args.query,
        limit=args.limit,
        watchlist_override=watchlist_override,
    )
    if args.limit is not None and args.limit >= 0:
        jobs = jobs[: args.limit]

    do_liveness = not bool(getattr(args, "no_check_liveness", False))
    do_save = not bool(getattr(args, "dry_run", False))

    liveness_map: dict[str, LivenessResult] = {}
    alive_jobs: list[JobPosting] = []
    expired_jobs: list[tuple[JobPosting, str]] = []
    for job in jobs:
        if do_liveness and job.url:
            lr = check_liveness(job.url)
            liveness_map[job.url] = lr
            if not lr.alive:
                expired_jobs.append((job, lr.reason or f"HTTP {lr.status_code}"))
                continue
        alive_jobs.append(job)

    _, filter_results = filter_jobs(alive_jobs, config=config)
    eligible_jobs: list[JobPosting] = []
    rejected_pairs: list[tuple[JobPosting, str]] = []
    rejected_jobs: list[dict[str, Any]] = []
    for job, fr in zip(alive_jobs, filter_results):
        if fr.passed:
            eligible_jobs.append(job)
        else:
            reason_txt = fr.reasons[0] if fr.reasons else "Reprovado nos filtros."
            rejected_pairs.append((job, reason_txt))
            rejected_jobs.append(
                {
                    "id": job.id,
                    "company": job.company,
                    "title": job.title,
                    "reasons": fr.reasons,
                }
            )

    if do_save:
        config.ensure_directories()
        for exp_job, exp_reason in expired_jobs:
            upsert_seen_jobs(config, [exp_job], status="expired", reason=_clean_text(exp_reason))
        for rej_job, rej_reason in rejected_pairs:
            upsert_seen_jobs(config, [rej_job], status="filtered", reason=_clean_text(rej_reason))
        if eligible_jobs:
            upsert_seen_jobs(config, eligible_jobs, status="novo", reason="Coleta via scan.")
        if "hn" in sources and (args.limit is None or args.limit > 0):
            try:
                cands = HnAlgoliaProvider().fetch_radar_candidates(
                    query=args.query, hits_per_page=args.limit
                )
                if cands:
                    upsert_radar_candidates(config, cands)
            except Exception as exc:
                limitations.append(f"Radar HN indisponível: {exc}")

    payload = {
        "ok": True,
        "sources": sources,
        "total_collected": len(jobs),
        "alive_count": len(alive_jobs),
        "eligible_count": len(eligible_jobs),
        "rejected_count": len(rejected_jobs),
        "jobs": [j.to_dict() for j in eligible_jobs],
        "rejected": rejected_jobs,
        "limitations": [_clean_text(lim) for lim in limitations],
    }

    if use_json:
        _print_json(payload)
    else:
        print(
            _clean_text(
                f"Varredura concluída ({', '.join(sources)}): {len(jobs)} coletada(s), "
                f"{len(alive_jobs)} ativa(s), {len(eligible_jobs)} elegível(is), "
                f"{len(rejected_jobs)} descartada(s)."
            )
        )
        for job in eligible_jobs:
            print(_clean_text(f"- {job.company}: {job.title} [{job.source}] ({job.url})"))
    return 0


def _cmd_evaluate(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    try:
        if args.job_file:
            job = _load_job_file(args.job_file)
        else:
            if not args.title or not args.company:
                raise ValueError("Informe --job-file ou os campos --title e --company.")
            job = _job_from_dict(
                {
                    "title": args.title,
                    "company": args.company,
                    "description": args.description or "",
                    "url": args.url or "",
                    "salary_min": args.salary_min,
                    "salary_max": args.salary_max,
                    "glassdoor": args.glassdoor,
                    "work_model": args.work_model or "",
                    "contract_type": args.contract_type or "",
                    "location": args.location or "",
                }
            )
    except (FileNotFoundError, ValueError) as exc:
        _print_error(str(exc), use_json)
        return 1

    ev = score_job(job, config=config)
    payload = {"ok": True, **ev.to_dict()}
    if not use_json:
        band_label = {
            "forte": "Forte (>=75%)",
            "borderline": "Borderline (65-74%)",
            "descarte": "Descarte (<65%)",
        }.get(ev.tier, ev.tier)
        print(
            _clean_text(
                f"Avaliação de fit para {job.company} ({job.title}): "
                f"{ev.fit_score}% | Faixa: {band_label} | Elegível: {'sim' if ev.eligible else 'não'}"
            )
        )
        for reason in ev.reasons:
            print(_clean_text(f"- {reason}"))
        if ev.notes:
            print(_clean_text(f"Observação: {ev.notes}"))
    _print_json(payload)
    return 0


def _cmd_verify_cv(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    cv_path = Path(args.cv_text)
    if not cv_path.exists() or not cv_path.is_file():
        _print_error(f"Arquivo de CV não encontrado: {cv_path}", use_json)
        return 1

    text = cv_path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        _print_error(f"Arquivo de CV vazio: {cv_path}", use_json)
        return 1

    result = verify_cv_facts(text, config=config)
    payload = {"ok": result.passed, **result.to_dict()}

    if use_json:
        _print_json(payload)
    else:
        status_str = "APROVADO" if result.passed else "REPROVADO"
        print(
            _clean_text(
                f"Verificação factual do CV: {status_str} "
                f"({len(result.violations)} violação(ões), {len(result.warnings)} alerta(s))."
            )
        )
        for v in result.violations:
            loc = f"linha {v.line}" if v.line else "geral"
            print(_clean_text(f"- [VIOLAÇÃO | {v.rule} | {loc}] {v.message}"))
        for w in result.warnings:
            loc = f"linha {w.line}" if w.line else "geral"
            print(_clean_text(f"- [ALERTA | {w.rule} | {loc}] {w.message}"))

    return 0 if result.passed else 1


def _cmd_ats_check(args: argparse.Namespace, use_json: bool) -> int:
    input_path = Path(args.input)
    if not input_path.exists() or not input_path.is_file():
        _print_error(f"Arquivo para checagem ATS não encontrado: {input_path}", use_json)
        return 1

    if args.expected_pages is not None and args.expected_pages <= 0:
        _print_error("Valor de --expected-pages deve ser maior que zero.", use_json)
        return 1

    keywords = (
        [k.strip() for k in args.keywords.split(",") if k.strip()]
        if args.keywords
        else None
    )
    result = check_ats_readability(
        input_path,
        job_keywords=keywords,
        expected_pages=args.expected_pages,
    )
    payload = {"ok": result.passed, **result.to_dict()}

    if use_json:
        _print_json(payload)
    else:
        status_str = "APROVADO" if result.passed else "REPROVADO"
        print(
            _clean_text(
                f"Checagem ATS: {status_str} | Palavras: {result.word_count} | "
                f"Seções: {', '.join(result.sections_found) or 'nenhuma'}"
            )
        )
        for err in result.errors:
            print(_clean_text(f"- [ERRO] {err}"))
        for warn in result.warnings:
            print(_clean_text(f"- [ALERTA] {warn}"))

    return 0 if result.passed else 1


def _cmd_crm(args: argparse.Namespace, config: AppConfig, use_json: bool) -> int:
    action = getattr(args, "crm_action", None)
    if not action:
        _print_error("Subcomando de CRM obrigatório.", use_json)
        return 1

    if action == "add-event":
        config.ensure_directories()
        raw_title = (getattr(args, "title", "") or "").strip()
        raw_stage = (getattr(args, "stage", "") or "").strip()
        resolved_job_id = (args.job_id or "").strip()
        if not resolved_job_id:
            comp_norm = args.company.strip().lower()
            resolved_job_id = f"{comp_norm}||{raw_title.lower()}" if raw_title else comp_norm
        resolved_event_type = (args.event_type or "").strip() or raw_stage or "stage_change"
        resolved_status = (args.status or "").strip() or raw_stage
        event_meta = {"title": raw_title} if raw_title else None
        event = add_crm_event(
            config,
            job_id=resolved_job_id,
            company=args.company,
            event_type=resolved_event_type,
            status=resolved_status,
            notes=args.notes or "",
            metadata=event_meta,
        )
        if use_json:
            _print_json({"ok": True, "event": event.to_dict()})
        else:
            print(_clean_text(f"Evento registrado no CRM: {event.event_id} ({event.company})."))
        return 0

    if action == "list":
        events = list_crm_events(
            config,
            job_id=args.job_id,
            company=args.company,
            event_type=args.event_type,
        )
        if use_json:
            _print_json({"ok": True, "events": [e.to_dict() for e in events]})
        else:
            print(_clean_text(f"Eventos encontrados no CRM: {len(events)}"))
            for ev in events:
                print(_clean_text(f"- [{ev.event_id}] {ev.company} ({ev.job_id}): {ev.event_type} [{ev.status}]"))
        return 0

    if action == "add-contact":
        config.ensure_directories()
        contact = add_crm_contact(
            config,
            company=args.company,
            name=args.name,
            role=args.role or "",
            channel=args.channel or "",
            notes=args.notes or "",
        )
        if use_json:
            _print_json({"ok": True, "contact": contact})
        else:
            print(_clean_text(f"Contato registrado no CRM: {contact['name']} ({contact['company']})."))
        return 0

    if action == "list-contacts":
        contacts = list_crm_contacts(config, company=args.company)
        if use_json:
            _print_json({"ok": True, "contacts": contacts})
        else:
            print(_clean_text(f"Contatos encontrados no CRM: {len(contacts)}"))
            for c in contacts:
                print(_clean_text(f"- {c.get('name')} ({c.get('company')}): {c.get('role', '')}"))
        return 0

    if action == "add-question":
        config.ensure_directories()
        tags = [t.strip() for t in args.skill_tags.split(",") if t.strip()]
        entry = add_question_entry(
            config,
            question=args.question,
            skill_tags=tags,
            company=args.company or "",
            stage=args.stage or "",
            answer_notes=args.answer_notes or "",
        )
        if use_json:
            _print_json({"ok": True, "question": entry})
        else:
            print(_clean_text(f"Pergunta registrada no banco: {entry['question_id']}."))
        return 0

    if action == "list-questions":
        questions = list_question_bank(
            config,
            skill_tag=args.skill_tag,
            company=args.company,
        )
        if use_json:
            _print_json({"ok": True, "questions": questions})
        else:
            print(_clean_text(f"Perguntas encontradas: {len(questions)}"))
            for q in questions:
                print(_clean_text(f"- [{q.get('company') or 'Geral'}] {q.get('question')}"))
        return 0

    if action == "upskill":
        target_job: JobPosting | None = None
        if args.job_file:
            try:
                target_job = _load_job_file(args.job_file)
            except (FileNotFoundError, ValueError) as exc:
                _print_error(str(exc), use_json)
                return 1
        report = build_upskill_report(config, target_job=target_job)
        if use_json:
            _print_json({"ok": True, **report})
        else:
            print(_clean_text(report["markdown"]), end="")
        return 0

    _print_error(f"Ação de CRM desconhecida: {action}", use_json)
    return 1


def _cmd_recover(config: AppConfig, use_json: bool) -> int:
    report = recover_state(config)
    payload = {"ok": True, **report}
    if use_json:
        _print_json(payload)
    else:
        print(
            _clean_text(
                f"Recuperação de estado concluída: {report.get('recovered_count', 0)} arquivo(s) reparado(s)."
            )
        )
        for label, info in report.get("files", {}).items():
            print(_clean_text(f"- {label}: {info.get('status')} ({info.get('path')})"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    common_flags = argparse.ArgumentParser(add_help=False)
    common_flags.add_argument("--data-dir", default=argparse.SUPPRESS, help="Diretório de dados isolado.")
    common_flags.add_argument("--reports-dir", default=argparse.SUPPRESS, help="Diretório de relatórios.")
    common_flags.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Saída em JSON.")

    parser = argparse.ArgumentParser(
        prog="automacao_vagas_cli.py",
        description="CLI unificado da automação de busca de vagas (PT-BR).",
    )
    parser.add_argument("--data-dir", default=None, help="Diretório de dados isolado.")
    parser.add_argument("--reports-dir", default=None, help="Diretório de relatórios.")
    parser.add_argument("--json", action="store_true", default=False, help="Saída em JSON.")

    sub = parser.add_subparsers(dest="command", required=True)

    # 1. run-daily
    p_daily = sub.add_parser("run-daily", parents=[common_flags], help="Executa o pipeline diário unificado.")
    p_daily.add_argument("--gmail-input", default=None, help="Caminho para dump HTML de alertas Glassdoor.")
    p_daily.add_argument("--output", default=None, help="Caminho opcional para salvar cópia do relatório.")
    p_daily.add_argument("--dry-run", action="store_true", help="Simula execução sem alterar arquivos de estado.")
    p_daily.add_argument("--sources", default="ats,gupy", help="Fontes separadas por vírgula (ats,gupy,hn).")
    p_daily.add_argument("--check-liveness", action="store_true", help="Verifica disponibilidade HTTP das vagas.")
    p_daily.add_argument("--query", default="Java", help="Termo de busca para Gupy/HN.")
    p_daily.add_argument("--limit", type=int, default=20, help="Limite de vagas por fonte.")
    p_daily.add_argument("--report-date", default=None, help="Data do relatório (AAAA-MM-DD).")

    # 2. parse-gmail
    p_gmail = sub.add_parser("parse-gmail", parents=[common_flags], help="Extrai vagas de dump HTML Glassdoor.")
    p_gmail.add_argument("--input", required=True, help="Caminho para o dump HTML.")
    p_gmail.add_argument("--compact", action="store_true", help="Saída compacta de uma linha por vaga.")

    # 3. scan
    p_scan = sub.add_parser("scan", parents=[common_flags], help="Varre fontes zero-token (ATS, Gupy, HN).")
    p_scan.add_argument("--sources", default="ats,gupy", help="Fontes separadas por vírgula (ats,gupy,hn).")
    p_scan.add_argument("--limit", type=int, default=20, help="Limite de vagas.")
    p_scan.add_argument("--watchlist", default=None, help="Caminho alternativo para watchlist JSON.")
    p_scan.add_argument("--query", default="Java", help="Termo de busca.")
    p_scan.add_argument("--check-liveness", action="store_true", help="Verifica disponibilidade HTTP das vagas.")
    p_scan.add_argument("--no-check-liveness", action="store_true", help="Desativa verificação HTTP de liveness.")
    p_scan.add_argument("--save", action="store_true", help="Persiste vagas elegíveis em seen_jobs.json.")
    p_scan.add_argument("--dry-run", action="store_true", help="Simula varredura sem persistir seen_jobs.json.")

    # 4. evaluate
    p_eval = sub.add_parser("evaluate", parents=[common_flags], help="Calcula score determinístico de fit (0-100%%).")
    p_eval.add_argument("--job-file", default=None, help="Arquivo JSON com dados da vaga.")
    p_eval.add_argument("--title", default=None, help="Título da vaga.")
    p_eval.add_argument("--company", default=None, help="Nome da empresa.")
    p_eval.add_argument("--description", default="", help="Descrição da vaga.")
    p_eval.add_argument("--url", default="", help="URL da vaga.")
    p_eval.add_argument("--salary-min", type=int, default=None, help="Salário mínimo.")
    p_eval.add_argument("--salary-max", type=int, default=None, help="Salário máximo.")
    p_eval.add_argument("--glassdoor", type=float, default=None, help="Nota Glassdoor.")
    p_eval.add_argument("--work-model", default="", help="Modalidade (remote, hybrid, onsite).")
    p_eval.add_argument("--contract-type", default="", help="Regime (CLT, PJ).")
    p_eval.add_argument("--location", default="", help="Localidade.")

    # 5. verify-cv
    p_vcv = sub.add_parser("verify-cv", parents=[common_flags], help="Valida regras de honestidade factual no CV.")
    p_vcv.add_argument("--cv-text", required=True, help="Caminho para arquivo de texto do CV.")

    # 6. ats-check
    p_ats = sub.add_parser("ats-check", parents=[common_flags], help="Verifica legibilidade ATS de CV.")
    p_ats.add_argument("--input", required=True, help="Caminho para arquivo TXT ou PDF do CV.")
    p_ats.add_argument("--keywords", default=None, help="Palavras-chave separadas por vírgula.")
    p_ats.add_argument("--expected-pages", type=int, default=None, help="Quantidade esperada de páginas.")

    # 7. crm
    p_crm = sub.add_parser("crm", parents=[common_flags], help="Gerencia CRM local e plano de upskill.")
    crm_sub = p_crm.add_subparsers(dest="crm_action", required=True)

    p_ce = crm_sub.add_parser("add-event", parents=[common_flags], help="Adiciona evento na timeline.")
    p_ce.add_argument("--job-id", default=None)
    p_ce.add_argument("--company", required=True)
    p_ce.add_argument("--event-type", default=None)
    p_ce.add_argument("--title", default="")
    p_ce.add_argument("--stage", default="")
    p_ce.add_argument("--status", default="")
    p_ce.add_argument("--notes", default="")

    p_cl = crm_sub.add_parser("list", parents=[common_flags], help="Lista eventos do CRM.")
    p_cl.add_argument("--job-id", default=None)
    p_cl.add_argument("--company", default=None)
    p_cl.add_argument("--event-type", default=None)

    p_cc = crm_sub.add_parser("add-contact", parents=[common_flags], help="Adiciona ou atualiza contato.")
    p_cc.add_argument("--company", required=True)
    p_cc.add_argument("--name", required=True)
    p_cc.add_argument("--role", default="")
    p_cc.add_argument("--channel", default="")
    p_cc.add_argument("--notes", default="")

    p_clc = crm_sub.add_parser("list-contacts", parents=[common_flags], help="Lista contatos do CRM.")
    p_clc.add_argument("--company", default=None)

    p_cq = crm_sub.add_parser("add-question", parents=[common_flags], help="Adiciona pergunta ao banco.")
    p_cq.add_argument("--question", required=True)
    p_cq.add_argument("--skill-tags", required=True)
    p_cq.add_argument("--company", default="")
    p_cq.add_argument("--stage", default="")
    p_cq.add_argument("--answer-notes", default="")

    p_clq = crm_sub.add_parser("list-questions", parents=[common_flags], help="Lista perguntas do banco.")
    p_clq.add_argument("--skill-tag", default=None)
    p_clq.add_argument("--company", default=None)

    p_cup = crm_sub.add_parser("upskill", parents=[common_flags], help="Gera mapa de lacunas de habilidades.")
    p_cup.add_argument("--job-file", default=None)

    # 8. recover
    sub.add_parser("recover", parents=[common_flags], help="Valida e repara arquivos de estado.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    use_json = bool(getattr(args, "json", False))
    config = load_config(
        data_dir=getattr(args, "data_dir", None),
        reports_dir=getattr(args, "reports_dir", None),
    )

    cmd = args.command
    if cmd == "run-daily":
        return _cmd_run_daily(args, config, use_json)
    if cmd == "parse-gmail":
        return _cmd_parse_gmail(args, config, use_json)
    if cmd == "scan":
        return _cmd_scan(args, config, use_json)
    if cmd == "evaluate":
        return _cmd_evaluate(args, config, use_json)
    if cmd == "verify-cv":
        return _cmd_verify_cv(args, config, use_json)
    if cmd == "ats-check":
        return _cmd_ats_check(args, use_json)
    if cmd == "crm":
        return _cmd_crm(args, config, use_json)
    if cmd == "recover":
        return _cmd_recover(config, use_json)

    _print_error(f"Subcomando desconhecido: {cmd}", use_json)
    return 1


if __name__ == "__main__":
    sys.exit(main())
