"""Validador de legibilidade ATS para CVs em texto ou PDF."""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(
    r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,3}\)[\s.-]*|\d{2,3}[\s.-]+)\d{4,5}[\s.-]?\d{4}"
    r"|\b9\d{4}[\s.-]?\d{4}\b"
)
_WIDE_GAP_RE = re.compile(r"\S\s{8,}\S")
_DATE_PERIOD_RE = re.compile(
    r"^(?:(?:jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|"
    r"feb|apr|may|aug|sep|oct|dec)[a-z]*[\s./-]*)?"
    r"(?:\d{1,2}[\s./-])?"
    r"(?:19|20)\d{2}"
    r"(?:\s*[-\u2013/]\s*(?:"
    r"(?:(?:jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|"
    r"feb|apr|may|aug|sep|oct|dec)[a-z]*[\s./-]*)?"
    r"(?:\d{1,2}[\s./-])?(?:19|20)\d{2}"
    r"|atual|presente|present|current|o\s+momento|atualmente|hoje"
    r"))?$",
    re.IGNORECASE,
)

_SECTION_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("resumo", (r"\bresumo\b", r"\bperfil\b", r"\bsobre\b", r"\bsummary\b", r"\bobjetivo\b")),
    ("experiencia", (r"\bexperiencias?\b", r"\bexperience\b", r"\bhistorico\s+profissional\b")),
    ("formacao", (r"\bformacao\b", r"\beducacao\b", r"\beducation\b", r"\bacademica\b")),
    ("habilidades", (r"\bhabilidades\b", r"\bcompetencias\b", r"\btecnologias\b", r"\bskills\b")),
)


def _strip_accents(text: str) -> str:
    """Remove acentos para correspondência determinística de seções e palavras-chave."""
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


@dataclass
class AtsCheckResult:
    """Resultado da análise de legibilidade e cobertura ATS de um CV."""

    passed: bool
    char_count: int
    word_count: int
    page_count: int | None
    sections_found: list[str] = field(default_factory=list)
    missing_sections: list[str] = field(default_factory=list)
    has_contact_info: bool = False
    multicolumn_risk: bool = False
    encoding_issues: list[str] = field(default_factory=list)
    matched_keywords: list[str] = field(default_factory=list)
    missing_keywords: list[str] = field(default_factory=list)
    keyword_coverage: float = 1.0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    extractor: str = "text"

    def to_dict(self) -> dict[str, Any]:
        """Serializa o resultado ATS para dicionário compatível com JSON."""
        return asdict(self)


def extract_text_from_pdf(pdf_path: str | Path) -> tuple[str, int | None, str]:
    """Extrai texto de um PDF tentando pdftotext, pypdf e pdfminer em ordem."""
    path = Path(pdf_path)
    if not path.exists() or not path.is_file():
        return "", None, "error: Arquivo PDF não encontrado."

    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run(
                [pdftotext_bin, "-layout", "-enc", "UTF-8", str(path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=30,
            )
            if proc.returncode == 0 and proc.stdout is not None:
                raw_text = proc.stdout
                page_count = len(raw_text.rstrip("\f").split("\f")) if raw_text.strip() else 0
                return raw_text, page_count, "pdftotext"
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(str(path))
        pages_text = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages_text), len(reader.pages), "pypdf"
    except Exception:
        pass

    try:
        from pdfminer.high_level import extract_text  # type: ignore[import-not-found]

        extracted = extract_text(str(path)) or ""
        page_count = len(extracted.rstrip("\f").split("\f")) if extracted.strip() else 0
        return extracted, page_count, "pdfminer"
    except Exception:
        pass

    return (
        "",
        None,
        "error: Nenhum extrator de PDF disponível (pdftotext, pypdf ou pdfminer) ou arquivo inválido.",
    )


def check_ats_readability(
    source: str | Path,
    job_keywords: Sequence[str] | None = None,
    is_pdf: bool | None = None,
    expected_pages: int | None = None,
) -> AtsCheckResult:
    """Analisa legibilidade ATS, encoding, seções, contato e cobertura de palavras-chave."""
    warnings: list[str] = []
    errors: list[str] = []
    page_count: int | None = None
    extractor = "text"

    treat_as_pdf = False
    file_path_source: Path | None = None
    if is_pdf is True:
        treat_as_pdf = True
    elif isinstance(source, Path):
        treat_as_pdf = source.suffix.lower() == ".pdf"
        if not treat_as_pdf:
            file_path_source = source
    elif isinstance(source, str):
        stripped_src = source.strip()
        if "\n" not in source and stripped_src.lower().endswith(".txt"):
            file_path_source = Path(stripped_src)
        elif len(source) < 300 and "\n" not in source:
            candidate = Path(source)
            suffix = candidate.suffix.lower()
            if suffix == ".pdf" and (is_pdf is None and candidate.exists()):
                treat_as_pdf = True
            elif suffix == ".pdf" and is_pdf is None and stripped_src.lower().endswith(".pdf"):
                treat_as_pdf = True

    if treat_as_pdf:
        text, page_count, extractor = extract_text_from_pdf(source)
        if extractor.startswith("error:"):
            errors.append(extractor.replace("error:", "", 1).strip())
    elif file_path_source is not None:
        if not file_path_source.exists() or not file_path_source.is_file():
            text = ""
            extractor = "error:file_not_found"
            errors.append("Arquivo de texto não encontrado.")
        else:
            text = file_path_source.read_text(encoding="utf-8", errors="replace")
            extractor = "txt_file"
    else:
        text = str(source or "")

    stripped_text = text.strip()
    char_count = len(stripped_text)
    word_count = len(stripped_text.split()) if stripped_text else 0

    if char_count == 0:
        errors.append("Conteúdo extraído está vazio.")
    elif char_count < 100:
        errors.append(
            f"Conteúdo muito curto ({char_count} caracteres); mínimo esperado é 100 caracteres."
        )

    if expected_pages is not None and page_count is not None and page_count != expected_pages:
        errors.append(
            f"Quantidade de páginas ({page_count}) diverge do esperado ({expected_pages})."
        )

    # Verificação de problemas de encoding
    encoding_issues: list[str] = []
    if "\ufffd" in text:
        encoding_issues.append("Caractere de substituição Unicode (U+FFFD) encontrado.")
    control_chars = [
        ch
        for ch in text
        if (ord(ch) < 32 and ch not in ("\n", "\r", "\t", "\f")) or (0x7F <= ord(ch) <= 0x9F)
    ]
    if control_chars:
        encoding_issues.append(
            f"Encontrados {len(control_chars)} caracteres de controle inválidos."
        )
    if encoding_issues:
        errors.extend(encoding_issues)

    # Seções padrão de CV
    norm_text = _strip_accents(text).lower()
    sections_found: list[str] = []
    missing_sections: list[str] = []
    for sec_name, patterns in _SECTION_PATTERNS:
        if any(re.search(pat, norm_text, re.IGNORECASE) for pat in patterns):
            sections_found.append(sec_name)
        else:
            missing_sections.append(sec_name)

    if not sections_found and char_count >= 100:
        errors.append("Nenhuma seção padrão de CV detectada (resumo, experiência, formação, habilidades).")
    elif missing_sections:
        warnings.append(
            f"Seções padrão ausentes ou não reconhecidas: {', '.join(missing_sections)}."
        )

    # Informações de contato
    has_email = bool(_EMAIL_RE.search(text))
    has_phone = bool(_PHONE_RE.search(text))
    has_contact_info = has_email or has_phone
    if not has_contact_info:
        warnings.append("Nenhuma informação de contato (e-mail ou telefone) detectada como texto literal.")

    # Heurística de risco de múltiplas colunas (ignora linhas com data/período à direita)
    wide_gap_lines = 0
    for line in text.splitlines():
        if not _WIDE_GAP_RE.search(line):
            continue
        parts = re.split(r"\s{8,}", line.strip())
        if len(parts) == 2 and _DATE_PERIOD_RE.match(parts[1].strip()):
            continue
        wide_gap_lines += 1
    multicolumn_risk = wide_gap_lines >= 3
    if multicolumn_risk:
        warnings.append(
            f"Possível layout em múltiplas colunas detectado ({wide_gap_lines} linhas com grandes espaçamentos)."
        )

    # Cobertura de palavras-chave da vaga
    matched_keywords: list[str] = []
    missing_keywords: list[str] = []
    seen_kw: set[str] = set()
    for kw in job_keywords or []:
        clean_kw = str(kw).strip()
        if not clean_kw:
            continue
        kw_key = _strip_accents(clean_kw).lower()
        if kw_key in seen_kw:
            continue
        seen_kw.add(kw_key)
        pattern = re.compile(rf"(?<!\w){re.escape(kw_key)}(?!\w)", re.IGNORECASE)
        if pattern.search(norm_text):
            matched_keywords.append(clean_kw)
        else:
            missing_keywords.append(clean_kw)

    total_kw = len(matched_keywords) + len(missing_keywords)
    keyword_coverage = round(len(matched_keywords) / total_kw, 4) if total_kw > 0 else 1.0

    passed = len(errors) == 0
    return AtsCheckResult(
        passed=passed,
        char_count=char_count,
        word_count=word_count,
        page_count=page_count,
        sections_found=sections_found,
        missing_sections=missing_sections,
        has_contact_info=has_contact_info,
        multicolumn_risk=multicolumn_risk,
        encoding_issues=encoding_issues,
        matched_keywords=matched_keywords,
        missing_keywords=missing_keywords,
        keyword_coverage=keyword_coverage,
        warnings=warnings,
        errors=errors,
        extractor=extractor,
    )
