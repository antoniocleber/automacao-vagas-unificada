"""Provedor e parser para alertas HTML do Glassdoor lidos via Gmail."""

from __future__ import annotations

import csv
import html
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..models import JobPosting
from .base import JobProvider


def clean_html_lines(fragment: str) -> list[str]:
    """Remove blocos condicionais MSO/comentários/tags e retorna linhas limpas."""
    # Remove apenas blocos MSO ocultos (ex: <!--[if mso]>...<![endif]-->), preservando <!--[if !mso]><!-->...<!--<![endif]-->
    text = re.sub(r"<!--\[if\s+(?:gte\s+)?mso[^\]]*\]>.*?<!\[endif\]-->", "", fragment, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<(style|script)[^>]*>.*?</\1>", "", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html.unescape(text)
    text = re.sub(r"<(style|script)[^>]*>.*?</\1>", "", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", text)
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if line:
            lines.append(line)
    return lines


def parse_card_fields(lines: list[str], age_from_url: str) -> dict[str, str]:
    """Extrai empresa, nota, cargo, localidade, salário e idade de um card Glassdoor."""
    filtered = [
        ln
        for ln in lines
        if ln not in {"★", "*", "•", "|", "Candidatura rápida", "Easy Apply"}
    ]
    company = ""
    rating = ""
    title = ""
    location = ""
    salary = ""

    idx = 0
    if idx < len(filtered):
        company = filtered[idx]
        idx += 1

    if idx < len(filtered):
        m_rat = re.fullmatch(r"(\d[.,]\d)\s*★?", filtered[idx])
        if m_rat:
            rating = m_rat.group(1).replace(".", ",")
            idx += 1

    if idx < len(filtered):
        title = filtered[idx]
        idx += 1

    if idx < len(filtered):
        location = filtered[idx]
        idx += 1

    for rest in filtered[idx:]:
        if (
            "R$" in rest
            or "mil" in rest.lower()
            or "k" in rest.lower()
            or "salário" in rest.lower()
            or "salario" in rest.lower()
        ):
            salary = rest
            break

    return {
        "company": company,
        "rating": rating or "nao verificada",
        "title": title,
        "location": location,
        "salary": salary or "nao informado",
        "age": age_from_url or "nao informada",
    }


def load_seen(seen_path: Path) -> tuple[set[str], set[str]]:
    """Carrega IDs e pares empresa||título já registrados em seen_jobs.json."""
    seen_ids: set[str] = set()
    seen_pairs: set[str] = set()
    if not seen_path.exists():
        return seen_ids, seen_pairs
    try:
        data = json.loads(seen_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return seen_ids, seen_pairs
    entries = data.get("seen", data) if isinstance(data, dict) else {}
    if not isinstance(entries, dict):
        return seen_ids, seen_pairs
    for key, val in entries.items():
        if not isinstance(val, dict):
            continue
        for text in (key, str(val.get("url", ""))):
            m = re.search(r"(?:jobListingId=|jl=)(\d+)", str(text))
            if m:
                seen_ids.add(m.group(1))
            elif str(text).strip().isdigit():
                seen_ids.add(str(text).strip())
        comp = str(val.get("company", "")).strip().lower()
        title = str(val.get("title", "")).strip().lower()
        if comp and title:
            seen_pairs.add(f"{comp}||{title}")
    return seen_ids, seen_pairs


def load_tracker_companies(tracker_path: Path) -> set[str]:
    """Carrega nomes de empresas já presentes no tracker CSV."""
    companies: set[str] = set()
    if not tracker_path.exists():
        return companies
    with tracker_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            comp = (row.get("company") or "").strip().lower()
            if comp:
                companies.add(comp.split("(")[0].strip())
    return companies


def _parse_age_days(age_str: str) -> int | None:
    """Converte string de idade (ex: '3d', '2w', '12h') em dias inteiros."""
    m = re.fullmatch(r"(\d+)([dhw])", (age_str or "").strip().lower())
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2)
    if unit == "h":
        return 0
    if unit == "d":
        return value
    if unit == "w":
        return value * 7
    return None


def _parse_rating(rating_str: str) -> float | None:
    """Converte nota em string (ex: '4,2') para float."""
    cleaned = (rating_str or "").strip().replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_salary_bounds(salary_str: str) -> tuple[int | None, int | None]:
    """Extrai faixa salarial aproximada em reais a partir de texto bruto."""
    if not salary_str or "nao informado" in salary_str.lower():
        return None, None
    matches = re.findall(r"(\d+(?:[.,]\d+)?)(?!\s*%)\s*(mil|k)?", salary_str, flags=re.I)
    values: list[int] = []
    for num_str, mult in matches:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", num_str):
            normalized = num_str.replace(".", "").replace(",", ".")
        else:
            normalized = num_str.replace(",", ".")
        num = float(normalized)
        if mult:
            num *= 1000
        elif num < 100:
            continue
        values.append(int(round(num)))
    if not values:
        return None, None
    return min(values), max(values)


def _infer_remote_type(location: str, title: str = "") -> str:
    """Infere modalidade de trabalho a partir da localidade e do título."""
    combined = f"{location} {title}".lower()
    if "remot" in combined or "home office" in combined:
        return "remote"
    if "híbrido" in combined or "hibrido" in combined or "hybrid" in combined:
        return "hybrid"
    if location.strip():
        return "onsite"
    return ""


def _extract_raw_jobs(
    raw: str,
    seen_ids: set[str],
    seen_pairs: set[str],
    tracker_companies: set[str],
) -> tuple[int, list[dict[str, Any]]]:
    """Extrai cards únicos de vagas do dump HTML bruto."""
    msg_chunks = re.split(r"(?:^|\n)--- Message \d+ ---\n", raw)
    if len(msg_chunks) > 1:
        email_count = len(msg_chunks) - 1
        chunks_to_parse = msg_chunks[1:]
    else:
        email_count = 1 if raw.strip() else 0
        chunks_to_parse = [raw] if raw.strip() else []

    anchor_re = re.compile(
        r"""<a[^>]+href=(["'])([^"']*(?:jobListingId=|jl=)(\d+)[^"']*)\1[^>]*>(.*?)</a>""",
        flags=re.S | re.I,
    )

    jobs_by_id: dict[str, dict[str, Any]] = {}
    for chunk in chunks_to_parse:
        subj_m = re.search(r"^Subject:\s*(.+)$", chunk, flags=re.M)
        date_m = re.search(r"^Date:\s*(.+)$", chunk, flags=re.M)
        subject = subj_m.group(1).strip() if subj_m else ""
        date_str = date_m.group(1).strip() if date_m else ""

        for m in anchor_re.finditer(chunk):
            href = html.unescape(m.group(2))
            job_id = m.group(3)
            body = m.group(4)
            if job_id in jobs_by_id:
                continue

            age_m = re.search(r"age(\d+[dhw])", href, flags=re.I)
            age_str = age_m.group(1) if age_m else ""
            lines = clean_html_lines(body)
            if len(lines) < 2:
                continue
            fields = parse_card_fields(lines, age_str)
            if not fields["title"]:
                continue

            comp_low = fields["company"].lower()
            pair_key = f"{comp_low}||{fields['title'].lower()}"
            already_seen = job_id in seen_ids or pair_key in seen_pairs
            in_tracker = any(tc and tc in comp_low for tc in tracker_companies)

            parsed_href = urlparse(href)
            if parsed_href.hostname in {"127.0.0.1", "localhost", "::1"}:
                job_url = href
            else:
                job_url = f"https://www.glassdoor.com.br/job-listing/j?jl={job_id}"

            jobs_by_id[job_id] = {
                "job_id": job_id,
                **fields,
                "url": job_url,
                "email_subject": subject,
                "email_date": date_str,
                "already_seen": already_seen,
                "in_tracker": in_tracker,
                "raw_lines": lines[:8],
            }

    return email_count, list(jobs_by_id.values())


def parse_raw_dump(raw: str, seen_path: Path, tracker_path: Path) -> dict[str, Any]:
    """Extrai e deduplica vagas de um dump bruto de e-mails do Glassdoor."""
    seen_ids, seen_pairs = load_seen(seen_path)
    tracker_companies = load_tracker_companies(tracker_path)
    email_count, all_jobs = _extract_raw_jobs(raw, seen_ids, seen_pairs, tracker_companies)
    new_jobs = [j for j in all_jobs if not j["already_seen"] and not j["in_tracker"]]
    return {
        "emails_read": email_count,
        "unique_jobs": len(all_jobs),
        "already_seen_or_tracker": len(all_jobs) - len(new_jobs),
        "new_jobs_count": len(new_jobs),
        "new_jobs": new_jobs,
    }


def parse_raw_dump_to_postings(
    raw: str,
    seen_path: Path | None = None,
    tracker_path: Path | None = None,
    include_seen: bool = False,
) -> list[JobPosting]:
    """Converte dump de alertas Glassdoor em lista de JobPosting."""
    if include_seen:
        seen_ids, seen_pairs, tracker_companies = set(), set(), set()
    else:
        seen_ids, seen_pairs = (
            load_seen(seen_path) if seen_path is not None else (set(), set())
        )
        tracker_companies = (
            load_tracker_companies(tracker_path) if tracker_path is not None else set()
        )

    _, all_jobs = _extract_raw_jobs(raw, seen_ids, seen_pairs, tracker_companies)
    target_jobs = (
        all_jobs
        if include_seen
        else [j for j in all_jobs if not j["already_seen"] and not j["in_tracker"]]
    )

    postings: list[JobPosting] = []
    for item in target_jobs:
        sal_min, sal_max = _parse_salary_bounds(item.get("salary", ""))
        postings.append(
            JobPosting(
                id=str(item["job_id"]),
                title=item["title"],
                company=item["company"],
                url=item["url"],
                source="glassdoor_gmail",
                location=item.get("location", ""),
                remote_type=_infer_remote_type(
                    item.get("location", ""),
                    item.get("title", ""),
                ),
                salary_raw=item.get("salary", ""),
                salary_min=sal_min,
                salary_max=sal_max,
                glassdoor_rating=_parse_rating(item.get("rating", "")),
                age_days=_parse_age_days(item.get("age", "")),
                published_at=item.get("email_date", ""),
                description=" | ".join(item.get("raw_lines", [])),
                raw=item,
            )
        )
    return postings


class GlassdoorGmailProvider(JobProvider):
    """Provedor que extrai vagas a partir de alertas HTML do Glassdoor."""

    source_name = "glassdoor_gmail"

    def fetch_jobs(
        self,
        raw_html: str = "",
        input_path: Path | None = None,
        seen_path: Path | None = None,
        tracker_path: Path | None = None,
        include_seen: bool = False,
        **_: Any,
    ) -> list[JobPosting]:
        """Extrai vagas do conteúdo HTML informado ou arquivo de dump."""
        content = raw_html
        if not content and input_path is not None:
            content = Path(input_path).read_text(encoding="utf-8", errors="replace")
        if not content:
            return []
        return parse_raw_dump_to_postings(
            content,
            seen_path=seen_path,
            tracker_path=tracker_path,
            include_seen=include_seen,
        )
