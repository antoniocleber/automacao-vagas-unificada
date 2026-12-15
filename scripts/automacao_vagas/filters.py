"""Filtros de elegibilidade baseados nas regras permanentes de busca de emprego."""

from __future__ import annotations

import email.utils
import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime

from .config import AppConfig, load_config
from .models import FilterResult, JobPosting

_JUNIOR_RE = re.compile(
    r"\b(j[uú]nior|jr\.?|est[aá]gio|estagi[aá]ri[oa]|trainee|intern|aprendiz)\b",
    re.IGNORECASE,
)
_FULLSTACK_FRONTEND_RE = re.compile(
    r"\b(full[\s-]?stack|front[\s-]?end)\b",
    re.IGNORECASE,
)
_LEADERSHIP_RE = re.compile(
    r"\b(tech\s+lead|engineering\s+manager|gerente|coordenador|head\s+of|cto|l[ií]der\s+t[eé]cnico|lideran[cç]a)\b",
    re.IGNORECASE,
)
_JAVA_AFFINITY_RE = re.compile(
    r"\b(java|spring\s*boot|spring\s+framework|spring\s+data|spring\s+mvc|spring\s+cloud|spring\s+security|spring\s+batch|spring\s+webflux|groovy|grails|jvm|hibernate|jpa)\b",
    re.IGNORECASE,
)
_NON_JAVA_STACK_RE = re.compile(
    r"(?<!\w)c#(?!\w)|(?<!\w)\.net\b|\b(rust|golang|python|django|flask|fastapi|dotnet|php|laravel|ruby|rails|react|angular|vue|swift|flutter|typescript|javascript|node\.?js|node|express|nestjs)\b",
    re.IGNORECASE,
)
_FOREIGN_ONLY_RE = re.compile(
    r"\b(us\s+only|us\s+work\s+authorization|nyc\s+only|europe\s+only|eu\s+only|somente\s+eua|canada\s+only)\b",
    re.IGNORECASE,
)
_FOREIGN_LOCATION_RE = re.compile(
    r"\b(united\s+states|usa|u\.s\.a?\.|us|london|uk|united\s+kingdom|portugal|lisboa|lisbon|europe|eu|canada|germany|berlin|spain|madrid|ireland|dublin|australia|nyc|san\s+francisco)\b",
    re.IGNORECASE,
)
_BR_LATAM_GLOBAL_RE = re.compile(
    r"\b(brasil|brazil|latam|latin\s+america|am[eé]rica\s+latina|worldwide|anywhere|global)\b",
    re.IGNORECASE,
)
_PJ_ONLY_RE = re.compile(
    r"\b(somente\s+pj|apenas\s+pj|exclusivamente\s+pj|regime\s+pj|contrata[cç][aã]o\s+pj|vaga\s+pj|100%\s+pj|"
    r"somente\s+b2b|apenas\s+b2b|exclusivamente\s+b2b|regime\s+b2b|contrata[cç][aã]o\s+b2b|contrato\s+b2b|modelo\s+b2b|vaga\s+b2b|100%\s+b2b|"
    r"(?:somente\s+|apenas\s+|exclusivamente\s+|regime\s+|contrata[cç][aã]o\s+|contrato\s+)?(?:contractor|pessoa\s+jur[ií]dica))\b",
    re.IGNORECASE,
)
_PJ_EMP_TYPE_RE = re.compile(
    r"\b(pj|b2b|contractor|pessoa\s+jur[ií]dica)\b",
    re.IGNORECASE,
)
_CLT_RE = re.compile(r"\bclt\b", re.IGNORECASE)
_CLT_NEGATION_RE = re.compile(
    r"\b(?:n[aã]o|sem|no|not|without|nenhum[a]?|dispensa|fora\s+de|exceto)\b",
    re.IGNORECASE,
)
_ENGLISH_MANDATORY_RE = re.compile(
    r"(ingl[eê]s\s+(?:fluente|avan[cç]ado)|flu[eê]ncia\s+em\s+ingl[eê]s|fluent\s+english|advanced\s+english|english\s+proficiency\s+required)",
    re.IGNORECASE,
)
_OPTIONAL_MARKERS = ("desejável", "desejavel", "diferencial", "opcional", "plus", "nice to have")
_AWS_MANDATORY_RE = re.compile(
    r"(?:aws[^.!?\n]{0,60}(?:obrigat[oó]ri[oa]|mandat[oó]ri[oa]|required|essencial|essential))|"
    r"(?:(?:obrigat[oó]ri[oa]|mandat[oó]ri[oa]|required|essencial|essential|s[oó]lida\s+experi[eê]ncia|experi[eê]ncia\s+s[oó]lida|dom[ií]nio)[^.!?\n]{0,60}\baws\b)",
    re.IGNORECASE,
)
_AWS_MANDATORY_HEADER_RE = re.compile(
    r"(?:requisitos?\s+obrigat[oó]ri[oa]s?|obrigat[oó]ri[oa]s?|essencia(?:l|is)|required(?:\s+skills)?|must[\s-]+have)\s*:",
    re.IGNORECASE,
)
_AWS_OPTIONAL_HEADER_RE = re.compile(
    r"(?:desej[aá]ve(?:l|is)|diferencia(?:l|is)|opciona(?:l|is)|nice\s+to\s+have|plus|benef[ií]cios?|sobre(?:\s+a\s+empresa|\s+n[oó]s)?)\s*:",
    re.IGNORECASE,
)


def _normalize_for_match(text: str) -> str:
    """Remove acentos e colapsa espaços para comparação determinística."""
    normalized = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _has_affirmative_clt(text: str) -> bool:
    """Retorna True se CLT aparecer sem negação na mesma cláusula (prefixo ou sufixo)."""
    clause_split_re = re.compile(r"[.;,!?\n()]")
    full = text or ""
    for match in _CLT_RE.finditer(full):
        before_raw = full[max(0, match.start() - 45) : match.start()]
        after_raw = full[match.end() : min(len(full), match.end() + 45)]
        prefix = clause_split_re.split(before_raw)[-1]
        suffix = clause_split_re.split(after_raw)[0]
        if not _CLT_NEGATION_RE.search(prefix) and not _CLT_NEGATION_RE.search(suffix):
            return True
    return False


def _is_generic_country_hybrid(location: str, remote_type: str) -> bool:
    """Verifica se a localidade é apenas país/região + híbrido sem cidade específica."""
    if remote_type == "onsite":
        return False
    norm = _normalize_for_match(location)
    if not re.match(r"^(?:brasil|brazil|br|latam)\b", norm):
        return False
    remainder = re.sub(r"^(?:brasil|brazil|br|latam)\b", "", norm, count=1)
    remainder = re.sub(
        r"\b(?:hibrido|hybrid|flexivel|flexible|modelo|model|workplace)\b",
        "",
        remainder,
    )
    remainder = re.sub(r"[\s\-_,./:|()\[\]]+", "", remainder)
    return remainder == ""


def _has_mandatory_aws(text: str) -> bool:
    """Detecta AWS obrigatório em linha única ou em lista de requisitos obrigatórios."""
    if _AWS_MANDATORY_RE.search(text):
        return True
    for header_match in _AWS_MANDATORY_HEADER_RE.finditer(text):
        after = text[header_match.end() :]
        blank_split = re.split(r"\r?\n\s*\r?\n", after, maxsplit=1)
        block = blank_split[0]
        opt_match = _AWS_OPTIONAL_HEADER_RE.search(block)
        if opt_match:
            block = block[: opt_match.start()]
        if re.search(r"\baws\b", block, re.IGNORECASE):
            return True
    return False


def _parse_published_date(raw_date: str) -> date | None:
    """Converte string ISO-8601 ou RFC-2822 em date."""
    cleaned = (raw_date or "").strip()
    if not cleaned:
        return None
    try:
        iso_candidate = cleaned.replace("Z", "+00:00")
        return datetime.fromisoformat(iso_candidate).date()
    except ValueError:
        pass
    if len(cleaned) >= 10:
        try:
            return date.fromisoformat(cleaned[:10])
        except ValueError:
            pass
    try:
        parsed_dt = email.utils.parsedate_to_datetime(cleaned)
        if parsed_dt is not None:
            return parsed_dt.date()
    except (TypeError, ValueError):
        pass
    return None


def _resolve_age_days(job: JobPosting, reference_date: date | None) -> int | None:
    """Determina a idade da vaga em dias a partir de age_days ou published_at."""
    if job.age_days is not None:
        return job.age_days
    pub_date = _parse_published_date(job.published_at)
    if pub_date is None:
        return None
    ref = reference_date or date.today()
    return max(0, (ref - pub_date).days)


def evaluate_eligibility(
    job: JobPosting,
    config: AppConfig | None = None,
    reference_date: date | None = None,
) -> FilterResult:
    """Avalia uma vaga contra todas as regras eliminatórias permanentes."""
    cfg = config or load_config()
    reasons: list[str] = []
    warnings: list[str] = []

    title = job.title or ""
    company = job.company or ""
    description = job.description or ""
    location = job.location or ""
    remote_type = (job.remote_type or "").strip().lower()
    emp_type = (job.employment_type or "").strip()
    tags_text = " ".join(job.tags or [])
    full_text = f"{title} {emp_type} {description} {tags_text}"

    # 1. Lista de bloqueio de empresas (normalizada sem acentos e espaços extras)
    comp_norm = _normalize_for_match(company)
    for blocked in cfg.company_block_list:
        blocked_norm = _normalize_for_match(blocked)
        if blocked_norm and blocked_norm in comp_norm:
            reasons.append(f"Empresa na lista de bloqueio: '{company}'.")
            break

    # 2. Nota mínima no Glassdoor
    if job.glassdoor_rating is not None and job.glassdoor_rating < cfg.min_glassdoor_rating:
        rating_fmt = f"{job.glassdoor_rating:.2f}".rstrip("0").rstrip(".")
        reasons.append(
            f"Nota Glassdoor {rating_fmt} abaixo do mínimo ({cfg.min_glassdoor_rating:.1f})."
        )

    # 3. Idade máxima da publicação (14 dias)
    age_days = _resolve_age_days(job, reference_date)
    if age_days is not None and age_days > cfg.max_listing_days:
        reasons.append(
            f"Vaga publicada há {age_days} dias (máximo permitido: {cfg.max_listing_days} dias)."
        )

    # 4. Regime de contratação (recusar somente PJ/B2B/Contractor; CLT ou CLT/PJ permitidos)
    has_clt = _has_affirmative_clt(f"{emp_type}\n{description}")
    if not has_clt:
        if _PJ_EMP_TYPE_RE.search(emp_type) or _PJ_ONLY_RE.search(full_text):
            reasons.append("Vaga somente PJ (regra exige contratação CLT).")

    # 5. Localidade e modalidade (remoto BR/LATAM/worldwide ou híbrido/presencial em Salvador)
    loc_combined = f"{location} {remote_type}".lower()
    is_salvador = "salvador" in loc_combined
    is_foreign_loc = bool(_FOREIGN_LOCATION_RE.search(location)) and not bool(
        _BR_LATAM_GLOBAL_RE.search(location)
    )
    explicit_hybrid_or_onsite = (
        remote_type in {"hybrid", "onsite"}
        or "hibrid" in _normalize_for_match(location)
        or "hybrid" in loc_combined
        or "presencial" in loc_combined
        or "onsite" in loc_combined
    )
    is_remote = (
        remote_type == "remote"
        or "remot" in loc_combined
        or "home office" in loc_combined
        or "worldwide" in loc_combined
        or "anywhere" in loc_combined
        or ("latam" in loc_combined and not explicit_hybrid_or_onsite)
    )
    if _FOREIGN_ONLY_RE.search(f"{location} {description}") or (is_remote and is_foreign_loc):
        reasons.append("Vaga restrita a residência ou localidade no exterior fora de Brasil/LATAM.")
    elif not is_salvador and not is_remote:
        if _is_generic_country_hybrid(location, remote_type):
            warnings.append(
                f"Modalidade híbrida sem cidade especificada ('{location}'); confirmar elegibilidade."
            )
        elif remote_type in {"hybrid", "onsite"} or location.strip():
            reasons.append(
                f"Modalidade presencial ou híbrida fora de Salvador ('{location or remote_type}')."
            )
        else:
            warnings.append("Localidade não informada na vaga.")

    # 6. Senioridade e papel (sem júnior/estágio/trainee, fullstack, frontend ou liderança formal)
    if _JUNIOR_RE.search(title):
        reasons.append("Nível incompatível (júnior, estágio ou trainee).")
    if _FULLSTACK_FRONTEND_RE.search(title) or re.search(
        r"\b(vaga\s+fullstack|perfil\s+fullstack)\b", description, re.IGNORECASE
    ):
        reasons.append("Papel fullstack ou frontend-first não elegível.")
    if _LEADERSHIP_RE.search(title):
        reasons.append("Cargo de liderança formal fora do escopo.")

    # 7. Inglês avançado/fluente obrigatório
    for match in _ENGLISH_MANDATORY_RE.finditer(full_text):
        start = max(0, match.start() - 40)
        end = min(len(full_text), match.end() + 40)
        window = full_text[start:end].lower()
        if not any(marker in window for marker in _OPTIONAL_MARKERS):
            reasons.append("Exige inglês avançado ou fluente como requisito obrigatório.")
            break

    # 8. AWS como requisito central/obrigatório
    aws_text = f"{description} {tags_text}"
    if re.search(r"\baws\b", title, re.IGNORECASE) or _has_mandatory_aws(aws_text):
        reasons.append("AWS aparece como requisito central ou obrigatório (experiência é zero).")
    elif re.search(r"\baws\b", aws_text, re.IGNORECASE):
        warnings.append("AWS mencionada na descrição ou tags; validar se é apenas desejável.")

    # 9. Afinidade com Java / Spring / Backend
    has_java = bool(_JAVA_AFFINITY_RE.search(full_text))
    has_non_java = bool(_NON_JAVA_STACK_RE.search(full_text))
    if has_non_java and not has_java:
        reasons.append("Stack incompatível sem Java/Spring/Groovy.")

    return FilterResult(
        passed=len(reasons) == 0,
        reasons=reasons,
        warnings=warnings,
        job_id=job.id,
        dedup_key=job.dedup_key(),
    )


def filter_jobs(
    jobs: Sequence[JobPosting],
    config: AppConfig | None = None,
    reference_date: date | None = None,
) -> tuple[list[JobPosting], list[FilterResult]]:
    """Filtra uma sequência de vagas e retorna (vagas_aprovadas, resultados_detalhados)."""
    cfg = config or load_config()
    accepted: list[JobPosting] = []
    results: list[FilterResult] = []
    for job in jobs:
        res = evaluate_eligibility(job, config=cfg, reference_date=reference_date)
        results.append(res)
        if res.passed:
            accepted.append(job)
    return accepted, results
