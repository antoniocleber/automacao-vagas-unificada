"""Testes unitários para scripts/automacao_vagas/state.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import AppConfig, load_config  # noqa: E402
from scripts.automacao_vagas.models import JobPosting, RadarCandidate  # noqa: E402
from scripts.automacao_vagas.state import (  # noqa: E402
    atomic_write_text,
    file_lock,
    load_radar_candidates,
    load_seen_jobs,
    load_tracker_rows,
    load_watchlist,
    recover_state,
    save_radar_candidates,
    save_seen_jobs,
    save_tracker_rows,
    save_watchlist,
    upsert_radar_candidates,
    upsert_seen_jobs,
    upsert_tracker_row,
)

FIXTURES_DIR = ROOT_DIR / "tests" / "e2e_automacao_vagas" / "fixtures"


class TestState(unittest.TestCase):
    """Valida escrita atômica, locks, persistência e recuperação de estado."""

    def _cfg(self, tmp: str) -> AppConfig:
        cfg = load_config(data_dir=tmp, reports_dir=Path(tmp) / "relatorios")
        cfg.ensure_directories()
        return cfg

    def test_atomic_write_creates_backup_and_lock_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "arquivo.txt"
            with file_lock(target):
                atomic_write_text(target, "v1", backup=True)
                atomic_write_text(target, "v2", backup=True)
            self.assertEqual(target.read_text(encoding="utf-8"), "v2")
            bak = target.with_name("arquivo.txt.bak")
            self.assertTrue(bak.exists())
            self.assertEqual(bak.read_text(encoding="utf-8"), "v1")

    def test_seen_jobs_upsert_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            job1 = JobPosting(
                id="9001001",
                title="Desenvolvedor Java",
                company="Acme Brasil",
                url="https://www.glassdoor.com.br/job-listing/j?jl=9001001",
                source="glassdoor_gmail",
                glassdoor_rating=4.2,
            )
            added1 = upsert_seen_jobs(cfg, [job1], status="novo", fit=82)
            added2 = upsert_seen_jobs(cfg, [job1], status="filtrado")
            self.assertEqual(added1, 1)
            self.assertEqual(added2, 0)
            loaded = load_seen_jobs(cfg)
            self.assertIn("9001001", loaded)
            self.assertEqual(loaded["9001001"]["status"], "filtrado")
            self.assertEqual(loaded["9001001"]["fit"], 82)
            self.assertEqual(loaded["9001001"]["glassdoor"], 4.2)
            self.assertRegex(loaded["9001001"]["first_seen"], r"^\d{4}-\d{2}-\d{2}$")

    def test_tracker_watchlist_and_radar_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            upsert_tracker_row(
                cfg,
                {
                    "id": "1001",
                    "company": "Pagamentos Bahia",
                    "title": "Java Senior",
                    "url": "https://exemplo.com/1001",
                    "source": "gupy",
                    "status": "avaliada",
                    "fit": "82",
                    "salary_info": "R$ 12 mil",
                },
            )
            upsert_tracker_row(
                cfg,
                {
                    "id": "1001",
                    "company": "Pagamentos Bahia",
                    "title": "Java Senior",
                    "status": "candidatada",
                    "applied_date": "2026-12-15",
                },
            )
            rows = load_tracker_rows(cfg)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "candidatada")
            self.assertEqual(rows[0]["fit"], "82")
            self.assertEqual(rows[0]["applied_date"], "2026-12-15")

            save_watchlist(cfg, [{"company": "Nubank", "ats": "greenhouse", "slug": "nubank"}])
            self.assertEqual(len(load_watchlist(cfg)), 1)

            cand = RadarCandidate(company="Fintech Sul", source="hn_algolia", stack_evidence=["java"])
            self.assertEqual(upsert_radar_candidates(cfg, [cand]), 1)
            self.assertEqual(upsert_radar_candidates(cfg, [cand]), 0)
            self.assertEqual(len(load_radar_candidates(cfg)), 1)

    def test_recover_state_from_backup_when_corrupted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            save_seen_jobs(cfg, {"1001": {"title": "Java", "company": "Acme"}})
            save_tracker_rows(cfg, [{"id": "1001", "company": "Acme", "title": "Java"}])
            # Segunda gravação gera os arquivos .bak válidos
            save_seen_jobs(cfg, {"1001": {"title": "Java", "company": "Acme"}})
            save_tracker_rows(cfg, [{"id": "1001", "company": "Acme", "title": "Java"}])

            # Corrompe os arquivos principais
            cfg.seen_jobs_path.write_text("{corrompido", encoding="utf-8")
            cfg.tracker_path.write_text("col_invalida\n123\n", encoding="utf-8")

            report = recover_state(cfg)
            self.assertEqual(report["recovered_count"], 2)
            self.assertEqual(report["files"]["seen_jobs"]["status"], "recovered_from_bak")
            self.assertEqual(report["files"]["tracker"]["status"], "recovered_from_bak")
            self.assertIn("1001", load_seen_jobs(cfg))
            self.assertEqual(len(load_tracker_rows(cfg)), 1)
            # Garante que o .bak não foi sobrescrito com o arquivo corrompido
            bak_seen = cfg.seen_jobs_path.with_name(f"{cfg.seen_jobs_path.name}.bak")
            self.assertIn("1001", json.loads(bak_seen.read_text(encoding="utf-8"))["seen"])

    def test_recover_state_without_backup_salvages_and_resets_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            corrupt_seen = (FIXTURES_DIR / "corrupt_seen_jobs.json").read_text(encoding="utf-8")
            corrupt_tracker = (FIXTURES_DIR / "corrupt_tracker.csv").read_text(encoding="utf-8")

            cfg.seen_jobs_path.write_text(corrupt_seen, encoding="utf-8")
            cfg.tracker_path.write_text(corrupt_tracker, encoding="utf-8")

            report = recover_state(cfg)
            self.assertEqual(report["recovered_count"], 2)
            # Após recuperação, os arquivos devem ser carregáveis sem erro
            seen = load_seen_jobs(cfg)
            rows = load_tracker_rows(cfg)
            self.assertIsInstance(seen, dict)
            self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
