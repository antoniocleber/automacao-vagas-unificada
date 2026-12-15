"""Motor determinístico de pontuação e classificação de fit para vagas."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from datetime import date

from .config import AppConfig, load_config
from .filters import evaluate_eligibility
from .models import EvaluationResult, JobPosting

# Pesos de palavras-chave alinhados ao perfil backend Java/Spring de Antonio Jesus
_CORE_STACK_WEIGHTS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Java", (r"\bjava\b",), 12),
    ("Java 17+", (r"\bjava\s*(?:17|21)\b",), 6),
    ("Spring Boot", (r"\bspring\s*boot\b",), 12),
    ("Spring", (r"\bspring\b",), 4),
    ("Spring Security", (r"\bspring\s*security\b",), 6),
    ("Spring Data", (r"\bspring\s*data\b",), 5),
    ("JPA", (r"\bjpa\b",), 5),
    ("Hibernate", (r"\bhibernate\b",), 5),
    ("REST", (r"\brest(?:ful)?\b", r"\bapis?\s+rest\b"), 5),
    ("Microsserviços", (r"\bmicros?servi[cç]os?\b", r"\bmicroservices?\b"), 7),
    ("RabbitMQ", (r"\brabbitmq\b",), 7),
    ("SQL Server", (r"\bsql\s*server\b",), 6),
    ("SQL", (r"\bsql\b",), 4),
    ("JUnit", (r"\bjunit(?:\s*5)?\b",), 5),
    ("Mockito", (r"\bmockito\b",), 4),
    ("Testcontainers", (r"\btestcontainers\b",), 5),
    ("Docker", (r"\bdocker\b",), 6),
    ("Gradle", (r"\bgradle\b",), 4),
    ("OpenAPI/Swagger", (r"\b(?:openapi|swagger)\b",), 4),
    ("PostgreSQL", (r"\bpostgres(?:ql)?\b",), 5),
    ("Kafka", (r"\bkafka\b",), 4),
)

_COMPLEMENTARY_STACK_WEIGHTS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Kubernetes", (r"\bkubernetes\b", r"\bk8s\b"), 5),
    ("Node.js", (r"\bnode\.?js\b",), 4),
    ("Groovy", (r"\bgroovy\b",), 4),
    ("Grails", (r"\bgrails\b",), 4),
    ("GitLab CI", (r"\bgitlab\s*ci\b",), 4),
    ("GitHub Actions", (r"\bgithub\s*actions\b",), 4),
    ("Datadog", (r"\bdatadog\b",), 4),
    ("GitHub Copilot", (r"\bgithub\s*copilot\b",), 3),
)

_FAMILIARITY_STACK_WEIGHTS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("MongoDB", (r"\bmongodb\b",), 3),
    ("Redis", (r"\bredis\b",), 3),
)

_DOMAIN_AFFINITY_WEIGHTS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("Pagamentos", (r"\bpagamentos?\b", r"\bpayments?\b", r"\bpix\b"), 6),
    ("Fintech", (r"\bfintech\b", r"\bbanc[aá]ri[oa]\b", r"\bfinanceir[oa]\b"), 6),
    ("Frota", (r"\bfrota\b", r"\bfleet\b"), 5),
    ("Logística", (r"\blog[ií]stica\b", r"\blogistics\b"), 5),
    ("Sistemas distribuídos", (r"\bsistemas?\s+distribu[ií]dos?\b", r"\bdistributed\s+systems?\b"), 5),
)

_PLENO_SENIOR_RE = re.compile(r"\b(pleno|s[eê]nior|senior|sr\.?|mid[\s-]?level)\b", re.IGNORECASE)
_REMOTE_GOOD_RE = re.compile(
    r"\b(remot[oa]?|home\s+office|brasil|brazil|latam|worldwide|anywhere|salvador)\b",
    re.IGNORECASE,
)


def _strip_accents(text: str) -> str:
    """Remove acentos para normalização determinística de busca."""
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _clamp(value: float, low: int = 0, high: int = 100) -> int:
    """Limita valor numérico ao intervalo inteiro [low, high] com arredondamento padrão."""
    rounded = int(value + 0.5) if value >= 0 else int(value - 0.5)
    return max(low, min(high, rounded))


def _match_weighted_terms(
    text: str,
    specs: Sequence[tuple[str, tuple[str, ...], int]],
) -> tuple[int, list[str]]:
    """Soma pesos das palavras-chave encontradas no texto e lista os nomes."""
    total = 0
    matched: list[str] = []
    for label, patterns, weight in specs:
        if any(re.search(pat, text, re.IGNORECASE) for pat in patterns):
            total += weight
            matched.append(label)
    return total, matched


def score_job(
    job: JobPosting,
    config: AppConfig | None = None,
    reference_date: date | None = None,
) -> EvaluationResult:
    """Calcula a pontuação determinística (0 a 100) e o tier de uma vaga."""
    cfg = config or load_config()
    filter_res = evaluate_eligibility(job, config=cfg, reference_date=reference_date)
    if not filter_res.passed:
        return EvaluationResult(
            job_id=job.id,
            dedup_key=job.dedup_key(),
            fit_score=0,
            tier="descarte",
            eligible=False,
            reasons=list(filter_res.reasons),
            persona_scores={},
            notes="Reprovado nos pré-filtros eliminatórios.",
            deal_breakers=list(filter_res.reasons),
        )

    title = job.title or ""
    description = job.description or ""
    location = job.location or ""
    remote_type = job.remote_type or ""
    emp_type = job.employment_type or ""
    tags_text = " ".join(job.tags or [])
    combined_raw = f"{title} {description} {tags_text} {emp_type} {location} {remote_type}"
    combined_norm = _strip_accents(combined_raw).lower()

    reasons: list[str] = []

    # 1. Pontuação técnica (ATS + Hiring Manager)
    core_pts, core_matched = _match_weighted_terms(combined_norm, _CORE_STACK_WEIGHTS)
    comp_pts, comp_matched = _match_weighted_terms(combined_norm, _COMPLEMENTARY_STACK_WEIGHTS)
    fam_pts, fam_matched = _match_weighted_terms(combined_norm, _FAMILIARITY_STACK_WEIGHTS)
    domain_pts, domain_matched = _match_weighted_terms(combined_norm, _DOMAIN_AFFINITY_WEIGHTS)

    # Base técnica realista para vagas Java/Spring elegíveis
    ats_raw = 32 + min(core_pts, 52) + min(comp_pts, 12) + min(fam_pts, 4)
    hm_raw = 30 + min(core_pts, 46) + min(comp_pts, 10) + min(domain_pts, 14) + min(fam_pts, 4)

    if core_matched:
        reasons.append(f"Stack principal aderente: {', '.join(core_matched[:8])}.")
    if comp_matched:
        reasons.append(f"Stack complementar presente: {', '.join(comp_matched[:5])}.")
    if fam_matched:
        reasons.append(f"Familiaridade adicional detectada: {', '.join(fam_matched)}.")
    if domain_matched:
        reasons.append(f"Afinidade de domínio: {', '.join(domain_matched)}.")

    # 2. Alinhamento de recrutamento (CLT, localidade/remoto, senioridade, Glassdoor)
    recruiter_raw = 55
    has_clt = bool(re.search(r"\bclt\b", f"{emp_type} {description}", re.IGNORECASE))
    if has_clt:
        recruiter_raw += 15
        reasons.append("Regime CLT explícito alinhado ao perfil.")

    loc_text = f"{location} {remote_type} {title}".lower()
    if _REMOTE_GOOD_RE.search(loc_text):
        recruiter_raw += 15
        reasons.append("Modalidade remota ou presencial/híbrida em Salvador compatível.")

    seniority_text = unicodedata.normalize("NFC", f"{title} {description}")
    if _PLENO_SENIOR_RE.search(seniority_text):
        recruiter_raw += 10
        reasons.append("Senioridade pleno/sênior alinhada.")

    if job.glassdoor_rating is not None:
        if job.glassdoor_rating >= 4.0:
            recruiter_raw += 10
        elif job.glassdoor_rating >= 3.5:
            recruiter_raw += 5

    # 3. Alinhamento de mercado e remuneração
    market_raw = 68
    if has_clt:
        market_raw += 8

    s_min = job.salary_min
    s_max = job.salary_max
    if s_min is not None and s_max is not None and s_min > s_max:
        s_min, s_max = s_max, s_min

    if (s_max is not None and s_max < cfg.min_salary_clt) or (
        s_max is None and s_min is not None and s_min < cfg.min_salary_clt
    ):
        market_raw -= 38
        hm_raw -= 10
        recruiter_raw -= 12
        if s_max is not None:
            reasons.append(
                f"Teto salarial informado (R$ {s_max}) abaixo do piso CLT (R$ {cfg.min_salary_clt})."
            )
        else:
            reasons.append(
                f"Salário mínimo informado (R$ {s_min}) abaixo do piso CLT (R$ {cfg.min_salary_clt})."
            )
    elif (s_min is not None and s_min >= 10000) or (
        s_max is not None and s_max >= 12000 and s_min is not None and s_min >= cfg.min_salary_clt
    ):
        market_raw += 20
        ref_val = s_min if (s_min is not None and s_min >= 10000) else s_max
        reasons.append(f"Faixa salarial competitiva (referência R$ {ref_val}).")
    elif (s_min is not None and s_min >= cfg.min_salary_clt) or (
        s_max is not None and s_max >= cfg.min_salary_clt
    ):
        market_raw += 12
        ref_val = s_max if s_max is not None else s_min
        reasons.append(f"Faixa salarial compatível com o piso (referência R$ {ref_val}).")

    if job.glassdoor_rating is not None and job.glassdoor_rating >= 4.0:
        market_raw += 10

    # 4. Lacunas e avisos dos filtros (ex.: AWS desejável)
    aws_warned = any("aws" in w.lower() for w in filter_res.warnings) or bool(
        re.search(r"\baws\b", f"{description} {tags_text}", re.IGNORECASE)
    )
    if aws_warned:
        hm_raw -= 8
        ats_raw -= 4
        reasons.append(
            "AWS citada como diferencial ou desejável (experiência atual é zero; ponto de evolução)."
        )

    for warn in filter_res.warnings:
        if "aws" not in warn.lower():
            reasons.append(f"Aviso de triagem: {warn}")

    persona_scores = {
        "ats": _clamp(ats_raw),
        "recruiter": _clamp(recruiter_raw),
        "hiring_manager": _clamp(hm_raw),
        "market_benchmarker": _clamp(market_raw),
    }

    weighted = (
        0.30 * persona_scores["ats"]
        + 0.20 * persona_scores["recruiter"]
        + 0.35 * persona_scores["hiring_manager"]
        + 0.15 * persona_scores["market_benchmarker"]
    )
    fit_score = _clamp(weighted)

    if fit_score >= cfg.fit_strong_threshold:
        tier = "forte"
        notes = (
            f"Fit forte ({fit_score}%): alta aderência técnica e operacional; "
            "elegível para apresentação ao usuário e aprovação."
        )
    elif fit_score >= cfg.fit_borderline_threshold:
        tier = "borderline"
        notes = (
            f"Fit limítrofe ({fit_score}%): aderência moderada; "
            "seguir apenas com transparência sobre lacunas."
        )
    else:
        tier = "descarte"
        notes = (
            f"Fit baixo ({fit_score}%): abaixo do limiar mínimo de {cfg.fit_borderline_threshold}%; "
            "recomendado pular."
        )

    return EvaluationResult(
        job_id=job.id,
        dedup_key=job.dedup_key(),
        fit_score=fit_score,
        tier=tier,
        eligible=True,
        reasons=reasons,
        persona_scores=persona_scores,
        notes=notes,
    )


def score_jobs(
    jobs: Sequence[JobPosting],
    config: AppConfig | None = None,
    reference_date: date | None = None,
) -> list[EvaluationResult]:
    """Avalia uma sequência de vagas e retorna a lista de EvaluationResult."""
    cfg = config or load_config()
    return [score_job(job, config=cfg, reference_date=reference_date) for job in jobs]
