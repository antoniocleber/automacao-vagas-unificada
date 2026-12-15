"""Persistência atômica, bloqueio multiplataforma e recuperação de estado."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig
from .models import JobPosting, RadarCandidate

if os.name == "nt":
    import msvcrt
else:
    import fcntl

TRACKER_COLUMNS = (
    "id",
    "company",
    "title",
    "url",
    "source",
    "fit",
    "status",
    "applied_date",
    "salary_info",
    "notes",
)


def _utc_now_iso() -> str:
    """Retorna timestamp UTC atual em formato ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _backup_path(target_path: Path) -> Path:
    """Retorna o caminho do arquivo de backup (.bak) correspondente."""
    return target_path.with_name(f"{target_path.name}.bak")


@contextmanager
def file_lock(target_path: Path) -> Iterator[None]:
    """Context manager de lock exclusivo multiplataforma usando arquivo .lock."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target_path.with_name(f"{target_path.name}.lock")
    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def atomic_write_text(
    target_path: Path,
    content: str,
    backup: bool = True,
) -> None:
    """Escreve conteúdo de forma atômica (arquivo temporário + fsync + os.replace)."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if backup and target_path.exists():
        shutil.copy2(target_path, _backup_path(target_path))

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_seen_jobs(config: AppConfig) -> dict[str, dict[str, Any]]:
    """Carrega o dicionário de vagas vistas de seen_jobs.json."""
    path = config.seen_jobs_path
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("seen_jobs.json não contém um objeto JSON válido.")
    entries = data.get("seen", data)
    if not isinstance(entries, dict):
        raise ValueError("Campo 'seen' em seen_jobs.json deve ser um objeto.")
    return {str(k): v for k, v in entries.items() if isinstance(v, dict)}


def save_seen_jobs(
    config: AppConfig,
    seen: dict[str, dict[str, Any]],
    backup: bool = True,
) -> None:
    """Salva o dicionário de vagas vistas em seen_jobs.json de forma atômica."""
    payload = {
        "seen": seen,
        "updated_at": _utc_now_iso(),
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with file_lock(config.seen_jobs_path):
        atomic_write_text(config.seen_jobs_path, serialized, backup=backup)


def upsert_seen_jobs(
    config: AppConfig,
    postings: Sequence[JobPosting],
    status: str = "novo",
    reason: str = "",
    fit: int | None = None,
) -> int:
    """Insere ou atualiza vagas em seen_jobs.json retornando quantidade de novas chaves."""
    with file_lock(config.seen_jobs_path):
        seen = load_seen_jobs(config) if config.seen_jobs_path.exists() else {}
        now_iso = _utc_now_iso()
        today_str = now_iso[:10]
        added = 0
        for job in postings:
            key = job.dedup_key()
            is_new = key not in seen
            if is_new:
                added += 1
            existing = seen.get(key, {})
            seen[key] = {
                "title": job.title,
                "company": job.company,
                "url": job.url,
                "first_seen": existing.get("first_seen", today_str),
                "fit": fit if fit is not None else existing.get("fit"),
                "status": status or existing.get("status", "novo"),
                "glassdoor": (
                    job.glassdoor_rating
                    if job.glassdoor_rating is not None
                    else existing.get("glassdoor")
                ),
                "reason": reason or existing.get("reason", ""),
                "source": job.source,
            }
        payload = {"seen": seen, "updated_at": now_iso}
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(config.seen_jobs_path, serialized, backup=True)
        return added


def _sanitize_csv_cell(val: Any) -> str:
    """Converte None para string vazia e neutraliza prefixos de formula injection em CSV."""
    if val is None:
        return ""
    text = str(val)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _serialize_tracker_csv(rows: Sequence[dict[str, Any]]) -> str:
    """Serializa linhas do tracker para CSV UTF-8."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(TRACKER_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        normalized = {col: _sanitize_csv_cell(row.get(col, "")) for col in TRACKER_COLUMNS}
        writer.writerow(normalized)
    return buffer.getvalue()


def load_tracker_rows(config: AppConfig) -> list[dict[str, str]]:
    """Carrega linhas do tracker CSV validando cabeçalho mínimo."""
    path = config.tracker_path
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        if not {"company", "title"}.issubset(set(fieldnames)):
            raise ValueError("Cabeçalho inválido em job_search_tracker.csv.")
        return [dict(row) for row in reader]


def save_tracker_rows(
    config: AppConfig,
    rows: Sequence[dict[str, str]],
    backup: bool = True,
) -> None:
    """Salva linhas do tracker CSV de forma atômica e com lock."""
    content = _serialize_tracker_csv(rows)
    with file_lock(config.tracker_path):
        atomic_write_text(config.tracker_path, content, backup=backup)


def upsert_tracker_row(config: AppConfig, row: dict[str, str]) -> None:
    """Insere ou atualiza uma linha no tracker CSV usando id ou empresa+título."""
    with file_lock(config.tracker_path):
        rows = load_tracker_rows(config) if config.tracker_path.exists() else []
        target_id = str(row.get("id") or row.get("job_id") or "").strip()
        target_pair = (
            str(row.get("company", "")).strip().lower(),
            str(row.get("title", "")).strip().lower(),
        )
        enriched = {**row}
        if target_id and not enriched.get("id"):
            enriched["id"] = target_id

        updated = False
        for idx, existing in enumerate(rows):
            ex_id = str(existing.get("id", "")).strip()
            ex_pair = (
                str(existing.get("company", "")).strip().lower(),
                str(existing.get("title", "")).strip().lower(),
            )
            if (target_id and ex_id == target_id) or (
                all(target_pair) and ex_pair == target_pair
            ):
                merged = dict(existing)
                for k, v in enriched.items():
                    if v is not None and str(v).strip() != "":
                        merged[k] = v
                    elif k not in merged:
                        merged[k] = "" if v is None else v
                rows[idx] = merged
                updated = True
                break
        if not updated:
            rows.append(enriched)

        atomic_write_text(config.tracker_path, _serialize_tracker_csv(rows), backup=True)


def _load_json_list(path: Path, wrapper_key: str) -> list[dict[str, Any]]:
    """Carrega lista de objetos de um JSON (lista direta ou sob chave wrapper)."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict) and isinstance(data.get(wrapper_key), list):
        return [item for item in data[wrapper_key] if isinstance(item, dict)]
    raise ValueError(f"Estrutura JSON inválida em {path.name}.")


def load_watchlist(config: AppConfig) -> list[dict[str, Any]]:
    """Carrega empresas monitoradas de company_watchlist.json."""
    return _load_json_list(config.watchlist_path, "companies")


def save_watchlist(
    config: AppConfig,
    items: Sequence[dict[str, Any]],
    backup: bool = True,
) -> None:
    """Salva empresas monitoradas em company_watchlist.json."""
    payload = {"companies": list(items), "updated_at": _utc_now_iso()}
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with file_lock(config.watchlist_path):
        atomic_write_text(config.watchlist_path, serialized, backup=backup)


def load_radar_candidates(config: AppConfig) -> list[dict[str, Any]]:
    """Carrega empresas candidatas de radar_candidates.json."""
    return _load_json_list(config.radar_path, "candidates")


def save_radar_candidates(
    config: AppConfig,
    items: Sequence[dict[str, Any]],
    backup: bool = True,
) -> None:
    """Salva empresas candidatas em radar_candidates.json."""
    payload = {"candidates": list(items), "updated_at": _utc_now_iso()}
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with file_lock(config.radar_path):
        atomic_write_text(config.radar_path, serialized, backup=backup)


def upsert_radar_candidates(
    config: AppConfig,
    candidates: Sequence[RadarCandidate],
) -> int:
    """Insere ou atualiza candidatos no radar deduplicando por nome da empresa."""
    with file_lock(config.radar_path):
        existing = (
            load_radar_candidates(config) if config.radar_path.exists() else []
        )
        by_name: dict[str, dict[str, Any]] = {
            str(item.get("company", "")).strip().lower(): item
            for item in existing
            if str(item.get("company", "")).strip()
        }
        added = 0
        for cand in candidates:
            key = cand.company.strip().lower()
            if not key:
                continue
            if key not in by_name:
                added += 1
            by_name[key] = cand.to_dict()
        payload = {"candidates": list(by_name.values()), "updated_at": _utc_now_iso()}
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(config.radar_path, serialized, backup=True)
        return added


def _salvage_seen_entries(raw_text: str) -> dict[str, dict[str, Any]]:
    """Tenta resgatar entradas completas de topo de um seen_jobs.json truncado."""
    salvaged: dict[str, dict[str, Any]] = {}
    decoder = json.JSONDecoder()
    seen_match = re.search(r'"seen"\s*:\s*\{', raw_text)
    if seen_match:
        pos = seen_match.end()
    else:
        brace_idx = raw_text.find("{")
        if brace_idx == -1:
            return salvaged
        pos = brace_idx + 1

    key_re = re.compile(r'\s*,?\s*"((?:[^"\\]|\\.)*)"\s*:\s*')
    n = len(raw_text)
    while pos < n:
        while pos < n and raw_text[pos] in " \t\r\n,":
            pos += 1
        if pos >= n or raw_text[pos] == "}":
            break
        key_match = key_re.match(raw_text, pos)
        if not key_match:
            break
        raw_key = key_match.group(1)
        try:
            key = json.loads(f'"{raw_key}"')
        except json.JSONDecodeError:
            key = raw_key
        val_start = key_match.end()
        try:
            obj, end_idx = decoder.raw_decode(raw_text, val_start)
        except json.JSONDecodeError:
            # Entrada de topo truncada: parar para nao promover objetos internos aninhados
            break
        if isinstance(obj, dict) and ("title" in obj or "company" in obj or "url" in obj):
            salvaged[str(key)] = obj
        pos = end_idx
    return salvaged


def recover_state(config: AppConfig) -> dict[str, Any]:
    """Detecta arquivos de estado corrompidos, restaura de .bak ou resgata dados válidos."""
    report: dict[str, Any] = {
        "files": {},
        "recovered_count": 0,
        "errors": [],
    }

    # 1. seen_jobs.json
    seen_path = config.seen_jobs_path
    if not seen_path.exists():
        report["files"]["seen_jobs"] = {"path": str(seen_path), "status": "missing"}
    else:
        try:
            load_seen_jobs(config)
            report["files"]["seen_jobs"] = {"path": str(seen_path), "status": "ok"}
        except Exception as exc:
            bak = _backup_path(seen_path)
            recovered = False
            if bak.exists():
                try:
                    bak_data = json.loads(bak.read_text(encoding="utf-8"))
                    if isinstance(bak_data, dict):
                        entries = bak_data.get("seen", bak_data)
                        if isinstance(entries, dict):
                            save_seen_jobs(config, entries, backup=False)
                            report["files"]["seen_jobs"] = {
                                "path": str(seen_path),
                                "status": "recovered_from_bak",
                                "entries": len(entries),
                            }
                            report["recovered_count"] += 1
                            recovered = True
                except Exception as bak_exc:
                    report["errors"].append(f"Falha ao ler backup de seen_jobs: {bak_exc}")
            if not recovered:
                raw_text = seen_path.read_text(encoding="utf-8", errors="replace")
                salvaged = _salvage_seen_entries(raw_text)
                save_seen_jobs(config, salvaged, backup=False)
                status = "salvaged" if salvaged else "reset_clean"
                report["files"]["seen_jobs"] = {
                    "path": str(seen_path),
                    "status": status,
                    "entries": len(salvaged),
                    "original_error": str(exc),
                }
                report["recovered_count"] += 1

    # 2. job_search_tracker.csv
    tracker_path = config.tracker_path
    if not tracker_path.exists():
        report["files"]["tracker"] = {"path": str(tracker_path), "status": "missing"}
    else:
        try:
            load_tracker_rows(config)
            report["files"]["tracker"] = {"path": str(tracker_path), "status": "ok"}
        except Exception as exc:
            bak = _backup_path(tracker_path)
            recovered = False
            if bak.exists():
                try:
                    with bak.open("r", encoding="utf-8", newline="") as f:
                        reader = csv.DictReader(f)
                        if reader.fieldnames and {"company", "title"}.issubset(set(reader.fieldnames)):
                            rows = [dict(r) for r in reader]
                            save_tracker_rows(config, rows, backup=False)
                            report["files"]["tracker"] = {
                                "path": str(tracker_path),
                                "status": "recovered_from_bak",
                                "rows": len(rows),
                            }
                            report["recovered_count"] += 1
                            recovered = True
                except Exception as bak_exc:
                    report["errors"].append(f"Falha ao ler backup do tracker: {bak_exc}")
            if not recovered:
                save_tracker_rows(config, [], backup=False)
                report["files"]["tracker"] = {
                    "path": str(tracker_path),
                    "status": "reset_clean",
                    "rows": 0,
                    "original_error": str(exc),
                }
                report["recovered_count"] += 1

    # 3. company_watchlist.json e radar_candidates.json
    json_list_targets = (
        ("watchlist", config.watchlist_path, "companies", save_watchlist),
        ("radar", config.radar_path, "candidates", save_radar_candidates),
    )
    for label, path, wrapper_key, saver in json_list_targets:
        if not path.exists():
            report["files"][label] = {"path": str(path), "status": "missing"}
            continue
        try:
            _load_json_list(path, wrapper_key)
            report["files"][label] = {"path": str(path), "status": "ok"}
        except Exception as exc:
            bak = _backup_path(path)
            recovered = False
            if bak.exists():
                try:
                    items = _load_json_list(bak, wrapper_key)
                    saver(config, items, backup=False)
                    report["files"][label] = {
                        "path": str(path),
                        "status": "recovered_from_bak",
                        "items": len(items),
                    }
                    report["recovered_count"] += 1
                    recovered = True
                except Exception as bak_exc:
                    report["errors"].append(f"Falha ao ler backup de {label}: {bak_exc}")
            if not recovered:
                saver(config, [], backup=False)
                report["files"][label] = {
                    "path": str(path),
                    "status": "reset_clean",
                    "items": 0,
                    "original_error": str(exc),
                }
                report["recovered_count"] += 1

    return report
