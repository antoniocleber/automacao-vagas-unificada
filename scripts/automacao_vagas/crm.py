"""CRM local de candidaturas, contatos, banco de perguntas e análise de upskill."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from .config import AppConfig
from .models import CrmEvent, JobPosting
from .state import atomic_write_text, file_lock, load_tracker_rows

# Base factual de habilidades do candidato (alinhada a .agents/rules/busca-emprego.md)
_KNOWN_SKILLS: frozenset[str] = frozenset(
    {
        "java",
        "java 17",
        "java 21",
        "spring",
        "spring boot",
        "spring security",
        "spring data",
        "jpa",
        "hibernate",
        "rest",
        "microsservicos",
        "microservices",
        "rabbitmq",
        "sql",
        "sql server",
        "postgresql",
        "postgres",
        "junit",
        "mockito",
        "testcontainers",
        "docker",
        "kubernetes",
        "gradle",
        "openapi",
        "swagger",
        "groovy",
        "grails",
        "node.js",
        "nodejs",
        "gitlab ci",
        "github actions",
        "datadog",
        "github copilot",
        "mongodb",
        "redis",
        "pagamentos",
        "fintech",
        "frota",
        "logistica",
        "sistemas distribuidos",
    }
)

# Catálogo de lacunas comuns e suas classificações
_GAP_CATALOG: tuple[tuple[str, tuple[str, ...], str, str, str], ...] = (
    ("AWS", (r"\baws\b", r"\bamazon\s+web\s+services\b"), "Critical", "[tooling]", "Experiência atual é zero; estudar fundamentos EC2, S3, IAM e ECS."),
    ("Kafka", (r"\bkafka\b",), "High", "[hard]", "Aprofundar Apache Kafka além de RabbitMQ (partições, consumer groups, idempotência)."),
    ("Inglês Técnico/Conversação", (r"\bingl[eê]s\b", r"\benglish\b"), "High", "[soft]", "Praticar leitura técnica e respostas curtas em entrevistas."),
    ("Observabilidade Avançada (OpenTelemetry/Prometheus)", (r"\bopentelemetry\b", r"\bprometheus\b", r"\bgrafana\b"), "Medium", "[tooling]", "Consolidar métricas e tracing distribuído além do uso básico de Datadog."),
    ("Terraform / IaC", (r"\bterraform\b", r"\biac\b"), "Medium", "[tooling]", "Estudar conceitos básicos de infraestrutura como código."),
    ("Certificação Java / Spring", (r"\bcertifica[cç][aã]o\b", r"\bocp\b"), "Low", "[credential]", "Avaliar certificação oficial caso exigida por empresas alvo."),
    ("GCP / Azure", (r"\bgcp\b", r"\bazure\b"), "Medium", "[tooling]", "Conhecer equivalentes de nuvem pública além do ambiente on-premise/pipeline."),
    ("GraphQL / gRPC", (r"\bgraphql\b", r"\bgrpc\b"), "Low", "[hard]", "Estudar contratos alternativos a REST caso apareçam em vagas alvo."),
    ("Arquitetura Orientada a Eventos", (r"\bevent[\s-]driven\b", r"\borientada\s+a\s+eventos\b"), "Medium", "[domain]", "Mapear padrões de saga, outbox e DLQ para complementar RabbitMQ."),
)


def _utc_now_iso() -> str:
    """Retorna timestamp UTC atual em formato ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip_accents(text: str) -> str:
    """Remove acentos para normalização consistente."""
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _default_crm_payload() -> dict[str, Any]:
    """Retorna estrutura vazia padrão para crm_events.json."""
    return {
        "events": [],
        "contacts": [],
        "question_bank": [],
        "updated_at": _utc_now_iso(),
    }


def _parse_crm_dict(raw: Any) -> dict[str, Any]:
    """Normaliza um dicionário carregado do JSON do CRM tratando campos nulos."""
    events_raw = raw.get("events")
    contacts_raw = raw.get("contacts")
    qb_raw = raw.get("question_bank")
    return {
        "events": [e for e in (events_raw if isinstance(events_raw, list) else []) if isinstance(e, dict)],
        "contacts": [c for c in (contacts_raw if isinstance(contacts_raw, list) else []) if isinstance(c, dict)],
        "question_bank": [q for q in (qb_raw if isinstance(qb_raw, list) else []) if isinstance(q, dict)],
        "updated_at": str(raw.get("updated_at") or _utc_now_iso()),
    }


def load_crm_data(config: AppConfig) -> dict[str, Any]:
    """Carrega dados completos do CRM local com fallback para backup (.bak) ou vazio."""
    path = config.crm_path
    bak_path = path.with_name(f"{path.name}.bak")
    for candidate in (path, bak_path):
        if not candidate.exists():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
            if not text.strip():
                continue
            raw = json.loads(text)
            if isinstance(raw, dict):
                return _parse_crm_dict(raw)
        except (OSError, json.JSONDecodeError):
            continue
    return _default_crm_payload()


def save_crm_data(
    config: AppConfig,
    data: dict[str, Any],
    backup: bool = True,
) -> None:
    """Salva os dados completos do CRM de forma atômica com lock."""
    events_raw = data.get("events")
    contacts_raw = data.get("contacts")
    qb_raw = data.get("question_bank")
    payload = {
        "events": list(events_raw) if isinstance(events_raw, list) else [],
        "contacts": list(contacts_raw) if isinstance(contacts_raw, list) else [],
        "question_bank": list(qb_raw) if isinstance(qb_raw, list) else [],
        "updated_at": _utc_now_iso(),
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with file_lock(config.crm_path):
        atomic_write_text(config.crm_path, serialized, backup=backup)


def add_crm_event(
    config: AppConfig,
    job_id: str,
    company: str,
    event_type: str,
    status: str = "",
    notes: str = "",
    metadata: dict[str, Any] | None = None,
    timestamp: str | None = None,
) -> CrmEvent:
    """Registra um novo evento de funil no CRM local e retorna o CrmEvent."""
    with file_lock(config.crm_path):
        data = load_crm_data(config) if config.crm_path.exists() else _default_crm_payload()
        event = CrmEvent(
            event_id=f"evt-{uuid.uuid4().hex[:12]}",
            job_id=job_id,
            company=company,
            event_type=event_type,
            timestamp=timestamp or _utc_now_iso(),
            status=status,
            notes=notes,
            metadata=dict(metadata) if metadata else {},
        )
        data["events"].append(event.to_dict())
        data["updated_at"] = _utc_now_iso()
        serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(config.crm_path, serialized, backup=True)
        return event


def list_crm_events(
    config: AppConfig,
    job_id: str | None = None,
    company: str | None = None,
    event_type: str | None = None,
) -> list[CrmEvent]:
    """Lista eventos do CRM com filtros opcionais por vaga, empresa ou estágio."""
    data = load_crm_data(config)
    results: list[CrmEvent] = []
    for raw in data["events"]:
        if job_id is not None and str(raw.get("job_id", "")) != job_id:
            continue
        if company is not None and company.strip().lower() not in str(raw.get("company", "")).strip().lower():
            continue
        if event_type is not None and str(raw.get("event_type", "")).strip().lower() != event_type.strip().lower():
            continue
        meta_raw = raw.get("metadata")
        results.append(
            CrmEvent(
                event_id=str(raw.get("event_id", "")),
                job_id=str(raw.get("job_id", "")),
                company=str(raw.get("company", "")),
                event_type=str(raw.get("event_type", "")),
                timestamp=str(raw.get("timestamp", "")),
                status=str(raw.get("status", "")),
                notes=str(raw.get("notes", "")),
                metadata=dict(meta_raw) if isinstance(meta_raw, dict) else {},
            )
        )
    return results


def add_crm_contact(
    config: AppConfig,
    company: str,
    name: str,
    role: str = "",
    channel: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Adiciona ou atualiza um contato no CRM local deduplicado por (empresa, nome)."""
    norm_key = (company.strip().lower(), name.strip().lower())
    with file_lock(config.crm_path):
        data = load_crm_data(config) if config.crm_path.exists() else _default_crm_payload()
        now_iso = _utc_now_iso()
        contact: dict[str, Any] | None = None
        for existing in data["contacts"]:
            ex_key = (
                str(existing.get("company", "")).strip().lower(),
                str(existing.get("name", "")).strip().lower(),
            )
            if ex_key == norm_key:
                existing["company"] = company
                existing["name"] = name
                existing["role"] = role or str(existing.get("role", ""))
                existing["channel"] = channel or str(existing.get("channel", ""))
                existing["notes"] = notes or str(existing.get("notes", ""))
                existing["updated_at"] = now_iso
                contact = existing
                break

        if contact is None:
            contact = {
                "contact_id": f"cnt-{uuid.uuid4().hex[:12]}",
                "company": company,
                "name": name,
                "role": role,
                "channel": channel,
                "notes": notes,
                "created_at": now_iso,
            }
            data["contacts"].append(contact)

        data["updated_at"] = now_iso
        serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(config.crm_path, serialized, backup=True)
        return contact


def list_crm_contacts(
    config: AppConfig,
    company: str | None = None,
) -> list[dict[str, Any]]:
    """Lista contatos cadastrados no CRM, filtrando opcionalmente por empresa."""
    data = load_crm_data(config)
    if company is None:
        return list(data["contacts"])
    needle = company.strip().lower()
    return [c for c in data["contacts"] if needle in str(c.get("company", "")).strip().lower()]


def add_question_entry(
    config: AppConfig,
    question: str,
    skill_tags: Sequence[str],
    company: str = "",
    stage: str = "",
    answer_notes: str = "",
) -> dict[str, Any]:
    """Registra ou atualiza uma pergunta no banco local deduplicada por (empresa, pergunta)."""
    norm_key = (company.strip().lower(), question.strip().lower())
    clean_tags = [str(tag).strip() for tag in skill_tags if str(tag).strip()]
    with file_lock(config.crm_path):
        data = load_crm_data(config) if config.crm_path.exists() else _default_crm_payload()
        now_iso = _utc_now_iso()
        entry: dict[str, Any] | None = None
        for existing in data["question_bank"]:
            ex_key = (
                str(existing.get("company", "")).strip().lower(),
                str(existing.get("question", "")).strip().lower(),
            )
            if ex_key == norm_key:
                raw_ex_tags = existing.get("skill_tags")
                ex_tags = [str(t).strip() for t in (raw_ex_tags if isinstance(raw_ex_tags, list) else []) if str(t).strip()]
                seen_lower = {t.lower() for t in ex_tags}
                for t in clean_tags:
                    if t.lower() not in seen_lower:
                        ex_tags.append(t)
                        seen_lower.add(t.lower())
                existing["skill_tags"] = ex_tags
                existing["stage"] = stage or str(existing.get("stage", ""))
                existing["answer_notes"] = answer_notes or str(existing.get("answer_notes", ""))
                existing["updated_at"] = now_iso
                entry = existing
                break

        if entry is None:
            entry = {
                "question_id": f"qst-{uuid.uuid4().hex[:12]}",
                "question": question,
                "skill_tags": clean_tags,
                "company": company,
                "stage": stage,
                "answer_notes": answer_notes,
                "created_at": now_iso,
            }
            data["question_bank"].append(entry)

        data["updated_at"] = now_iso
        serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(config.crm_path, serialized, backup=True)
        return entry


def list_question_bank(
    config: AppConfig,
    skill_tag: str | None = None,
    company: str | None = None,
) -> list[dict[str, Any]]:
    """Lista perguntas do banco local com filtro opcional por tag ou empresa."""
    data = load_crm_data(config)
    results: list[dict[str, Any]] = []
    for item in data["question_bank"]:
        if skill_tag is not None:
            raw_tags = item.get("skill_tags")
            tags_iter = raw_tags if isinstance(raw_tags, list) else []
            tags_lower = [str(t).strip().lower() for t in tags_iter]
            if skill_tag.strip().lower() not in tags_lower:
                continue
        if company is not None:
            if company.strip().lower() not in str(item.get("company", "")).strip().lower():
                continue
        results.append(item)
    return results


def _sanitize_report_field(text: str) -> str:
    """Remove travessão e quebras de linha de campos retornados no relatório."""
    return (text or "").replace("\u2014", ", ").replace("\r", " ").replace("\n", " ").strip()


def build_upskill_report(
    config: AppConfig,
    target_job: JobPosting | None = None,
) -> dict[str, Any]:
    """Gera análise estruturada de lacunas e relatório Markdown em PT-BR sem travessão."""
    corpus_parts: list[str] = []
    mode = "agregado"
    source_label = "Tracker de candidaturas"

    if target_job is not None:
        mode = "direcionado"
        source_label = _sanitize_report_field(f"{target_job.company}: {target_job.title}")
        corpus_parts.append(
            f"{target_job.title} {target_job.description} {' '.join(target_job.tags or [])}"
        )
    else:
        try:
            rows = load_tracker_rows(config)
        except ValueError:
            rows = []
        for row in rows:
            corpus_parts.append(
                f"{row.get('title', '')} {row.get('company', '')} {row.get('notes', '')}"
            )

    corpus_norm = _strip_accents(" ".join(corpus_parts)).lower()

    gaps: list[dict[str, Any]] = []
    for name, patterns, priority, category, recommendation in _GAP_CATALOG:
        mentions = sum(len(re.findall(pat, corpus_norm, re.IGNORECASE)) for pat in patterns)
        if mentions > 0 or (target_job is None and name == "AWS"):
            gaps.append(
                {
                    "skill": _sanitize_report_field(name),
                    "priority": _sanitize_report_field(priority),
                    "category": _sanitize_report_field(category),
                    "mentions": mentions,
                    "recommendation": _sanitize_report_field(recommendation),
                }
            )

    priority_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    gaps.sort(key=lambda g: (priority_order.get(str(g["priority"]), 9), -int(g["mentions"]), str(g["skill"])))

    covered_skills = sorted(
        skill for skill in _KNOWN_SKILLS if re.search(rf"\b{re.escape(skill)}\b", corpus_norm)
    )

    lines: list[str] = [
        f"# Plano de Upskill ({mode.capitalize()})",
        "",
        f"- **Origem analisada:** {source_label}",
        f"- **Lacunas identificadas:** {len(gaps)}",
        f"- **Habilidades já cobertas no perfil:** {', '.join(covered_skills) if covered_skills else 'Base Java/Spring'}",
        "",
        "## Lacunas Priorizadas",
        "",
    ]
    if gaps:
        lines.append("| Prioridade | Categoria | Habilidade | Ocorrências | Ação recomendada |")
        lines.append("| :--- | :--- | :--- | :---: | :--- |")
        for gap in gaps:
            lines.append(
                f"| {gap['priority']} | {gap['category']} | {gap['skill']} | "
                f"{gap['mentions']} | {gap['recommendation']} |"
            )
    else:
        lines.append("Nenhuma lacuna adicional identificada para o escopo analisado.")

    markdown = "\n".join(lines).replace("\u2014", ", ") + "\n"
    return {
        "mode": mode,
        "source": source_label,
        "covered_skills": covered_skills,
        "gaps": gaps,
        "markdown": markdown,
    }
