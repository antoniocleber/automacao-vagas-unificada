#!/usr/bin/env python3
"""
Extrai e deduplica vagas de alertas HTML do Glassdoor lidos via `gmail readonly read`.
Não modifica seen_jobs.json nem executa nenhuma ação externa.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import load_config  # noqa: E402
from scripts.automacao_vagas.providers.glassdoor_gmail import (  # noqa: E402
    clean_html_lines,
    load_seen,
    load_tracker_companies,
    parse_card_fields,
    parse_raw_dump,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

__all__ = [
    "clean_html_lines",
    "parse_card_fields",
    "load_seen",
    "load_tracker_companies",
    "parse_raw_dump",
    "main",
]


def main() -> int:
    """Ponto de entrada CLI compatível para parsing de alertas do Glassdoor."""
    cfg = load_config()
    parser = argparse.ArgumentParser(description="Parser de alertas HTML do Glassdoor.")
    parser.add_argument(
        "--input",
        "-i",
        help="Arquivo com saída de gmail readonly read (ou stdin).",
    )
    parser.add_argument("--seen", default=str(cfg.seen_jobs_path))
    parser.add_argument("--tracker", default=str(cfg.tracker_path))
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Exibe resumo compacto em linhas.",
    )
    args = parser.parse_args()

    if args.input:
        raw = Path(args.input).read_text(encoding="utf-8", errors="replace")
    else:
        raw = sys.stdin.read()

    result = parse_raw_dump(raw, Path(args.seen), Path(args.tracker))
    if args.compact:
        print(
            f"EMAILS={result['emails_read']} UNIQUE={result['unique_jobs']} "
            f"SEEN_OR_TRACKER={result['already_seen_or_tracker']} NEW={result['new_jobs_count']}"
        )
        for j in result["new_jobs"]:
            print(
                f"{j['job_id']} | {j['company']} ({j['rating']}) | {j['title']} | "
                f"{j['location']} | {j['salary']} | {j['age']} | {j['url']}"
            )
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
