"""Verificador determinístico de honestidade factual para CVs e cartas."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from .config import AppConfig, load_config

_YEARS_RE = re.compile(
    r"(?<!\w)(\+\s*)?(\d+(?:[.,]\d+)?)(\s*\+)?[\s-]*(?:anos?|years?)\b(\s*\+)?",
    re.IGNORECASE,
)
_OVER_SIX_RE = re.compile(
    r"(?:\b(?:mais\s+de|acima\s+de|superior\s+a|more\s+than|over)\s+|>\s*)(\d+(?:[.,]\d+)?)[\s-]*(?:anos?|years?)\b",
    re.IGNORECASE,
)
_MONTHS_RE = re.compile(r"\b(\d+)\s*(?:meses|months?)\b", re.IGNORECASE)
_YEAR_RANGE_RE = re.compile(
    r"\b((?:19|20)\d{2})\s*(?:-|–|a|até)\s*((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_OPEN_YEAR_RANGE_RE = re.compile(
    r"\b((?:19|20)\d{2})\s*(?:-|–|a|até)\s*(?:atual(?:mente)?|presente|present|current|hoje|o\s+momento)\b",
    re.IGNORECASE,
)
_AWS_RE = re.compile(
    r"(?:\b(?:aws|amazon\s+web\s+services|ec2|s3|ecs|eks|rds|dynamodb|"
    r"cloudformation|cloudwatch|sqs|sns|fargate|elastic\s+beanstalk|route\s*53|cloudfront|sagemaker|"
    r"vpc|ebs|efs|ses|kms|api\s+gateway|eventbridge|kinesis|cognito|ecr|cdk|aurora|elasticache)\b|"
    r"\baws\s+lambda\b|(?<!expressões\s)(?<!expressoes\s)\blambda\b(?!\s+expressions?))",
    re.IGNORECASE,
)
_AWS_IAM_RE = re.compile(r"\bIAM\b")
_AWS_ALLOWED_CONTEXT_RE = re.compile(
    r"(?:sem\s+experi[eê]ncia|zero\s+experi[eê]ncia|n[aã]o\s+(?:possui?|tenho|tem)\s+experi[eê]ncia|"
    r"(?:0|zero)\s+anos?|plano\s+de\s+evolu[cç][aã]o|em\s+desenvolvimento|a\s+desenvolver|"
    r"pontos?\s+(?:de\s+evolu[cç][aã]o|a\s+desenvolver)|(?:estudo(?:s)?|estudando)|objetivo\s+de\s+estudo|"
    r"no\s+aws\s+experience)",
    re.IGNORECASE,
)
_LEADERSHIP_RE = re.compile(
    r"\b(liderei\s+(?:a\s+)?equipe|liderei\s+(?:o\s+)?time|arquitetei\s+sozinho|"
    r"l[ií]der\s+formal|gest[aã]o\s+de\s+pessoas|gestor\s+de\s+equipe)\b",
    re.IGNORECASE,
)
_MAXIFROTA_RE = re.compile(r"\bmaxifrota\b", re.IGNORECASE)
_DISALLOWED_AI_RE = re.compile(r"\b(claude(?:\s*code)?|gemini|chatgpt)\b", re.IGNORECASE)
_MONGO_REDIS_RE = re.compile(r"\b(mongodb|redis)\b", re.IGNORECASE)
_PROFICIENCY_RE = re.compile(
    r"\b(profici[eê]ncia|avan[cç]ad[oa]|especialista|s[eê]nior|senior|dom[ií]nio|"
    r"experi[eê]ncia\s+s[oó]lida|s[oó]lida\s+experi[eê]ncia)\b",
    re.IGNORECASE,
)
_FAMILIARITY_QUALIFIER_RE = re.compile(
    r"\b(familiaridade|no[cç][oõ]es|b[aá]sic[oa]|pontual|pontuais)\b",
    re.IGNORECASE,
)
_ROLE_TITLE_PREFIX_RE = re.compile(
    r"\b(?:desenvolvedor|developer|backend|back-end|engenheiro|engineer|analista)\s+(?:\w+\s+)?$",
    re.IGNORECASE,
)
_EVENT_DRIVEN_RE = re.compile(
    r"\b(arquitetura\s+orientada\s+a\s+eventos|event[\s-]driven(?:\s+architecture)?)\b",
    re.IGNORECASE,
)
_EVENT_QUALIFIER_RE = re.compile(
    r"\b(rabbitmq|filas?\s+ass[ií]ncronas?|mensageria|async\s+queues?|sem\s+arquitetura|n[aã]o\s+usar)\b",
    re.IGNORECASE,
)
_K8S_ADMIN_RE = re.compile(
    r"\b(administra[cç][aã]o\s+de\s+clusters?|administrador\s+de\s+clusters?|"
    r"cluster\s+admin(?:istration)?|administrar\s+clusters?)\b",
    re.IGNORECASE,
)
_ALURA_84_RE = re.compile(r"\b84\s*(?:h|horas)\b", re.IGNORECASE)


def _is_section_boundary(line: str) -> bool:
    """Identifica linha em branco ou cabeçalho de seção para conter janela contextual."""
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.startswith("#"):
        return True
    if stripped.isupper() and len(stripped) <= 40:
        return True
    return False


@dataclass
class FactViolation:
    """Representa uma violação ou alerta de honestidade factual no texto."""

    rule: str
    severity: str
    excerpt: str
    message: str
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializa a violação para dicionário compatível com JSON."""
        return asdict(self)


@dataclass
class FactCheckResult:
    """Resultado consolidado da verificação factual de CV ou carta."""

    passed: bool
    violations: list[FactViolation] = field(default_factory=list)
    warnings: list[FactViolation] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializa o resultado completo para dicionário compatível com JSON."""
        return {
            "passed": self.passed,
            "violations": [v.to_dict() for v in self.violations],
            "warnings": [w.to_dict() for w in self.warnings],
        }


def verify_cv_facts(text: str, config: AppConfig | None = None) -> FactCheckResult:
    """Verifica um texto de CV/carta contra as regras invioláveis de honestidade."""
    cfg = config or load_config()
    violations: list[FactViolation] = []
    warnings: list[FactViolation] = []

    normalized_text = unicodedata.normalize("NFC", text or "")
    lines = normalized_text.splitlines()
    for idx, line_text in enumerate(lines, start=1):
        excerpt = line_text.strip()[:160]

        # 1. Limite máximo de anos por tecnologia (> 6 anos), no máximo 1 violação por linha
        years_violated = False
        for match in _OVER_SIX_RE.finditer(line_text):
            years = float(match.group(1).replace(",", "."))
            if years >= cfg.max_tech_years:
                violations.append(
                    FactViolation(
                        rule="max_tech_years",
                        severity="error",
                        excerpt=excerpt,
                        message=(
                            f"Expressão '{match.group(0)}' excede o limite máximo de "
                            f"{cfg.max_tech_years} anos."
                        ),
                        line=idx,
                    )
                )
                years_violated = True
                break
        if not years_violated:
            for match in _YEARS_RE.finditer(line_text):
                years = float(match.group(2).replace(",", "."))
                has_plus = bool(match.group(1) or match.group(3) or match.group(4))
                if years > cfg.max_tech_years or (has_plus and years >= cfg.max_tech_years):
                    violations.append(
                        FactViolation(
                            rule="max_tech_years",
                            severity="error",
                            excerpt=excerpt,
                            message=(
                                f"Tempo de experiência informado ({match.group(0)}) excede o limite "
                                f"máximo permitido de {cfg.max_tech_years} anos."
                            ),
                            line=idx,
                        )
                    )
                    years_violated = True
                    break

        if not years_violated:
            for match in _MONTHS_RE.finditer(line_text):
                months = int(match.group(1))
                if months > cfg.max_tech_years * 12:
                    violations.append(
                        FactViolation(
                            rule="max_tech_years",
                            severity="error",
                            excerpt=excerpt,
                            message=(
                                f"Tempo em meses informado ({match.group(0)}) excede o limite "
                                f"máximo permitido de {cfg.max_tech_years} anos."
                            ),
                            line=idx,
                        )
                    )
                    years_violated = True
                    break

        if not years_violated:
            for match in _YEAR_RANGE_RE.finditer(line_text):
                start_y = int(match.group(1))
                end_y = int(match.group(2))
                if end_y >= start_y and (end_y - start_y) > cfg.max_tech_years:
                    violations.append(
                        FactViolation(
                            rule="max_tech_years",
                            severity="error",
                            excerpt=excerpt,
                            message=(
                                f"Intervalo de anos '{match.group(0)}' ({end_y - start_y} anos) "
                                f"excede o limite máximo de {cfg.max_tech_years} anos."
                            ),
                            line=idx,
                        )
                    )
                    years_violated = True
                    break

        if not years_violated:
            current_year = date.today().year
            for match in _OPEN_YEAR_RANGE_RE.finditer(line_text):
                start_y = int(match.group(1))
                if current_year >= start_y and (current_year - start_y) > cfg.max_tech_years:
                    violations.append(
                        FactViolation(
                            rule="max_tech_years",
                            severity="error",
                            excerpt=excerpt,
                            message=(
                                f"Intervalo aberto '{match.group(0)}' ({current_year - start_y} anos) "
                                f"excede o limite máximo de {cfg.max_tech_years} anos."
                            ),
                            line=idx,
                        )
                    )
                    years_violated = True
                    break

        # 2. AWS = 0 (permitir apenas contexto negativo explícito ou plano de evolução)
        if cfg.aws_years == 0:
            all_aws_matches = sorted(
                list(_AWS_RE.finditer(line_text)) + list(_AWS_IAM_RE.finditer(line_text)),
                key=lambda m: m.start(),
            )
            if all_aws_matches:
                prev_header_ok = (
                    idx >= 2
                    and lines[idx - 2].strip().endswith(":")
                    and bool(_AWS_ALLOWED_CONTEXT_RE.search(lines[idx - 2]))
                )
                for aws_match in all_aws_matches:
                    aws_start = max(0, aws_match.start() - 80)
                    aws_end = min(len(line_text), aws_match.end() + 80)
                    left_aws = line_text[aws_start : aws_match.start()]
                    right_aws = line_text[aws_match.end() : aws_end]
                    for sep in (";", ".", "!", "?"):
                        if sep in left_aws:
                            left_aws = left_aws.rsplit(sep, 1)[-1]
                        if sep in right_aws:
                            right_aws = right_aws.split(sep, 1)[0]
                    aws_window = (
                        left_aws + line_text[aws_match.start() : aws_match.end()] + right_aws
                    )
                    if not _AWS_ALLOWED_CONTEXT_RE.search(aws_window) and not prev_header_ok:
                        violations.append(
                            FactViolation(
                                rule="aws_zero_experience",
                                severity="error",
                                excerpt=excerpt,
                                message=(
                                    "Menção a AWS sem contexto explícito de ausência de experiência "
                                    "ou plano de evolução (experiência real em AWS é zero)."
                                ),
                                line=idx,
                            )
                        )
                        break

        # 3. Proibição absoluta de travessão (U+2014) e LaTeX '---'
        if "\u2014" in line_text or "---" in line_text:
            violations.append(
                FactViolation(
                    rule="no_em_dash",
                    severity="error",
                    excerpt=excerpt,
                    message="Uso proibido de travessão (U+2014 ou LaTeX '---') detectado no texto.",
                    line=idx,
                )
            )

        # 4. Proibição de liderança formal ou arquiteto solo
        lead_match = _LEADERSHIP_RE.search(line_text)
        if lead_match:
            violations.append(
                FactViolation(
                    rule="no_formal_leadership",
                    severity="error",
                    excerpt=excerpt,
                    message=(
                        f"Afirmação não permitida de liderança formal ou autoria isolada "
                        f"('{lead_match.group(0)}')."
                    ),
                    line=idx,
                )
            )

        # 5. Ferramenta de IA na MaxiFrota (apenas GitHub Copilot Enterprise)
        ai_match = _DISALLOWED_AI_RE.search(line_text)
        if ai_match:
            cur = idx - 1
            context_lines = [lines[cur]]
            pos = cur - 1
            while pos >= 0:
                if _is_section_boundary(lines[pos]):
                    if lines[pos].strip() and _MAXIFROTA_RE.search(lines[pos]):
                        context_lines.append(lines[pos])
                    break
                context_lines.append(lines[pos])
                pos -= 1
            for fwd in (1,):
                pos = cur + fwd
                if pos >= len(lines) or _is_section_boundary(lines[pos]):
                    break
                context_lines.append(lines[pos])
            context_block = " ".join(context_lines)
            if _MAXIFROTA_RE.search(context_block):
                ai_name = ai_match.group(0)
                violations.append(
                    FactViolation(
                        rule="maxifrota_ai_tool",
                        severity="error",
                        excerpt=excerpt,
                        message=(
                            f"Ferramenta '{ai_name}' atribuída ao contexto da MaxiFrota "
                            "(apenas GitHub Copilot Enterprise é permitido)."
                        ),
                        line=idx,
                    )
                )

        # 6. MongoDB e Redis: apenas familiaridade, sem proficiência/especialista
        for mr_match in _MONGO_REDIS_RE.finditer(line_text):
            win_start = 0
            win_end = min(len(line_text), mr_match.end() + 25)
            local_seg = line_text[win_start:win_end]
            rel_pos = mr_match.start() - win_start
            left_part = local_seg[:rel_pos]
            right_part = local_seg[rel_pos:]
            right_after = right_part[len(mr_match.group(0)) :]
            for sep in (":", ";", "."):
                if sep in left_part:
                    left_part = left_part.rsplit(sep, 1)[-1]
            if not re.match(r"^\s*[:;.]", right_after):
                for sep in (";", "."):
                    if sep in right_part:
                        right_part = right_part.split(sep, 1)[0]
            bounded_seg = left_part + right_part

            if _FAMILIARITY_QUALIFIER_RE.search(bounded_seg):
                continue

            prof_match = _PROFICIENCY_RE.search(bounded_seg)
            if prof_match:
                prof_word = prof_match.group(0).lower()
                if prof_word in ("senior", "sênior"):
                    before_prof = bounded_seg[: prof_match.start()]
                    if _ROLE_TITLE_PREFIX_RE.search(before_prof):
                        continue
                violations.append(
                    FactViolation(
                        rule="mongo_redis_familiarity_only",
                        severity="error",
                        excerpt=excerpt,
                        message=(
                            "MongoDB e Redis devem ser citados apenas como familiaridade, "
                            "nunca como proficiência, nível avançado ou especialista."
                        ),
                        line=idx,
                    )
                )
                break

        # 7. Arquitetura orientada a eventos sem qualificação explícita de filas/RabbitMQ
        if _EVENT_DRIVEN_RE.search(line_text) and not _EVENT_QUALIFIER_RE.search(line_text):
            violations.append(
                FactViolation(
                    rule="event_driven_unqualified",
                    severity="error",
                    excerpt=excerpt,
                    message=(
                        "Uso de 'arquitetura orientada a eventos' / 'event-driven' sem "
                        "qualificação explícita para filas assíncronas com RabbitMQ."
                    ),
                    line=idx,
                )
            )

        # 8. Kubernetes: proibido afirmar administração de cluster
        if _K8S_ADMIN_RE.search(line_text):
            violations.append(
                FactViolation(
                    rule="kubernetes_no_cluster_admin",
                    severity="error",
                    excerpt=excerpt,
                    message=(
                        "Não afirmar administração de cluster Kubernetes (uso restrito a "
                        "pipeline e subida de versão de APIs)."
                    ),
                    line=idx,
                )
            )

        # 9. Alura: alertar carga horária desatualizada (84h em vez de 86h)
        if _ALURA_84_RE.search(line_text):
            warnings.append(
                FactViolation(
                    rule="alura_hours_outdated",
                    severity="warning",
                    excerpt=excerpt,
                    message=(
                        "Carga horária desatualizada detectada ('84h' / '84 horas'). "
                        "O total ajustado dos 10 cursos na Alura é 86h."
                    ),
                    line=idx,
                )
            )

    return FactCheckResult(
        passed=len(violations) == 0,
        violations=violations,
        warnings=warnings,
    )
