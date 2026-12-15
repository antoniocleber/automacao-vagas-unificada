"""Testes unitários para scripts/automacao_vagas/config.py."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

# Garante que a raiz do workspace esteja no sys.path ao executar via unittest discover
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas import AppConfig, __version__, load_config  # noqa: E402
from scripts.automacao_vagas.config import WORKSPACE_ROOT  # noqa: E402


_ENV_KEYS = (
    "AUTOMACAO_VAGAS_DATA_DIR",
    "AUTOMACAO_VAGAS_SEEN_PATH",
    "AUTOMACAO_VAGAS_TRACKER_PATH",
    "AUTOMACAO_VAGAS_WATCHLIST_PATH",
    "AUTOMACAO_VAGAS_RADAR_PATH",
    "AUTOMACAO_VAGAS_CRM_PATH",
    "AUTOMACAO_VAGAS_DAILY_METRICS_PATH",
    "AUTOMACAO_VAGAS_REPORTS_DIR",
    "AUTOMACAO_VAGAS_BLOCKLIST",
)


class TestConfig(unittest.TestCase):
    """Valida resolução de caminhos, precedência e constantes de domínio."""

    def _clean_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in _ENV_KEYS:
            env.pop(key, None)
        return env

    def test_version_and_exports(self) -> None:
        self.assertTrue(__version__)
        self.assertIsNotNone(AppConfig)
        self.assertIsNotNone(load_config)

    def test_default_fallback_when_env_and_arg_unset(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cfg = load_config()
            expected_data_dir = (Path.home() / ".automacao_vagas").resolve()
            self.assertEqual(cfg.workspace_root, WORKSPACE_ROOT)
            self.assertEqual(cfg.data_dir, expected_data_dir)
            self.assertEqual(cfg.seen_jobs_path, expected_data_dir / "seen_jobs.json")
            self.assertEqual(cfg.tracker_path, expected_data_dir / "job_search_tracker.csv")
            self.assertEqual(cfg.watchlist_path, expected_data_dir / "company_watchlist.json")
            self.assertEqual(cfg.radar_path, expected_data_dir / "radar_candidates.json")
            self.assertEqual(cfg.crm_path, expected_data_dir / "crm_events.json")
            self.assertEqual(cfg.daily_metrics_path, expected_data_dir / "daily.jsonl")
            self.assertEqual(cfg.reports_dir, WORKSPACE_ROOT / "relatorios")

    def test_env_var_data_dir_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_DATA_DIR"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config()
                resolved_tmp = Path(tmp).resolve()
                self.assertEqual(cfg.data_dir, resolved_tmp)
                self.assertEqual(cfg.seen_jobs_path, resolved_tmp / "seen_jobs.json")
                self.assertEqual(cfg.tracker_path, resolved_tmp / "job_search_tracker.csv")

    def test_explicit_data_dir_arg_precedence_over_env_var(self) -> None:
        with tempfile.TemporaryDirectory() as env_dir, tempfile.TemporaryDirectory() as arg_dir:
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_DATA_DIR"] = env_dir
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config(data_dir=arg_dir)
                resolved_arg = Path(arg_dir).resolve()
                self.assertEqual(cfg.data_dir, resolved_arg)
                self.assertEqual(cfg.seen_jobs_path, resolved_arg / "seen_jobs.json")

    def test_tilde_and_env_var_expansion(self) -> None:
        with tempfile.TemporaryDirectory() as fake_home:
            env = self._clean_env()
            env["HOME"] = fake_home
            env["CUSTOM_SUBDIR"] = "vagas_sub"
            env["AUTOMACAO_VAGAS_DATA_DIR"] = "~/$CUSTOM_SUBDIR"
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config()
                expected = (Path(fake_home) / "vagas_sub").resolve()
                self.assertEqual(cfg.data_dir, expected)

    def test_individual_file_overrides_and_blocklist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_DATA_DIR"] = str(tmp_path / "base")
            env["AUTOMACAO_VAGAS_SEEN_PATH"] = str(tmp_path / "custom_seen.json")
            env["AUTOMACAO_VAGAS_TRACKER_PATH"] = str(tmp_path / "custom_tracker.csv")
            env["AUTOMACAO_VAGAS_WATCHLIST_PATH"] = str(tmp_path / "custom_watch.json")
            env["AUTOMACAO_VAGAS_RADAR_PATH"] = str(tmp_path / "custom_radar.json")
            env["AUTOMACAO_VAGAS_CRM_PATH"] = str(tmp_path / "custom_crm.json")
            env["AUTOMACAO_VAGAS_DAILY_METRICS_PATH"] = str(tmp_path / "custom_daily.jsonl")
            env["AUTOMACAO_VAGAS_REPORTS_DIR"] = str(tmp_path / "custom_reports")
            env["AUTOMACAO_VAGAS_BLOCKLIST"] = "Empresa A, Empresa B , ,Empresa C"
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config()
                self.assertEqual(cfg.seen_jobs_path, tmp_path / "custom_seen.json")
                self.assertEqual(cfg.tracker_path, tmp_path / "custom_tracker.csv")
                self.assertEqual(cfg.watchlist_path, tmp_path / "custom_watch.json")
                self.assertEqual(cfg.radar_path, tmp_path / "custom_radar.json")
                self.assertEqual(cfg.crm_path, tmp_path / "custom_crm.json")
                self.assertEqual(cfg.daily_metrics_path, tmp_path / "custom_daily.jsonl")
                self.assertEqual(cfg.reports_dir, tmp_path / "custom_reports")
                self.assertEqual(
                    cfg.company_block_list,
                    ("Empresa A", "Empresa B", "Empresa C"),
                )

    def test_ensure_directories_creates_data_and_reports_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            data_dir = tmp_path / "dados_locais"
            reports_dir = tmp_path / "relatorios_custom"
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_REPORTS_DIR"] = str(reports_dir)
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config(data_dir=data_dir)
                self.assertFalse(data_dir.exists())
                self.assertFalse(reports_dir.exists())
                cfg.ensure_directories()
                self.assertTrue(data_dir.is_dir())
                self.assertTrue(reports_dir.is_dir())

    def test_domain_and_honesty_constants_and_immutability(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cfg = load_config()
            self.assertEqual(cfg.max_tech_years, 6)
            self.assertEqual(cfg.aws_years, 0)
            self.assertEqual(cfg.max_listing_days, 14)
            self.assertEqual(cfg.min_glassdoor_rating, 3.0)
            self.assertEqual(cfg.fit_strong_threshold, 75)
            self.assertEqual(cfg.fit_borderline_threshold, 65)
            self.assertEqual(cfg.min_salary_clt, 7000)
            with self.assertRaises(FrozenInstanceError):
                cfg.aws_years = 1  # type: ignore[misc]

    def test_explicit_reports_dir_arg_precedence_over_env_var(self) -> None:
        with tempfile.TemporaryDirectory() as env_dir, tempfile.TemporaryDirectory() as arg_dir:
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_REPORTS_DIR"] = env_dir
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config(reports_dir=arg_dir)
                self.assertEqual(cfg.reports_dir, Path(arg_dir).resolve())

    def test_data_dir_with_surrounding_whitespace_and_tilde(self) -> None:
        with tempfile.TemporaryDirectory() as fake_home:
            env = self._clean_env()
            env["HOME"] = fake_home
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config(data_dir="  ~/my_vagas  ")
                expected = (Path(fake_home) / "my_vagas").resolve()
                self.assertEqual(cfg.data_dir, expected)

    def test_whitespace_workspace_root_falls_back_to_default(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cfg_spaces = load_config(workspace_root="   ")
            cfg_empty = load_config(workspace_root="")
            self.assertEqual(cfg_spaces.workspace_root, WORKSPACE_ROOT)
            self.assertEqual(cfg_empty.workspace_root, WORKSPACE_ROOT)

    def test_ensure_directories_creates_override_parents_outside_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            data_dir = tmp_path / "data"
            reports_dir = tmp_path / "reports"
            env = self._clean_env()
            env["AUTOMACAO_VAGAS_SEEN_PATH"] = str(tmp_path / "ext_seen" / "seen_jobs.json")
            env["AUTOMACAO_VAGAS_TRACKER_PATH"] = str(tmp_path / "ext_tracker" / "tracker.csv")
            env["AUTOMACAO_VAGAS_CRM_PATH"] = str(tmp_path / "ext_crm" / "nested" / "crm.json")
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = load_config(data_dir=data_dir, reports_dir=reports_dir)
                cfg.ensure_directories()
                self.assertTrue(data_dir.is_dir())
                self.assertTrue(reports_dir.is_dir())
                self.assertTrue((tmp_path / "ext_seen").is_dir())
                self.assertTrue((tmp_path / "ext_tracker").is_dir())
                self.assertTrue((tmp_path / "ext_crm" / "nested").is_dir())


if __name__ == "__main__":
    unittest.main()
