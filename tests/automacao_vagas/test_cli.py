"""Testes unitários e de integração para scripts/automacao_vagas_cli.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import load_config  # noqa: E402
from scripts.automacao_vagas.providers.base import default_http_fetcher  # noqa: E402
from tests.e2e_automacao_vagas.helpers import (  # noqa: E402
    LocalMockApiServer,
    TempDataWorkspace,
    assert_zero_travessao,
    fixture_path,
    parse_json_from_output,
    run_cli,
)


class TestCliUnitAndIntegration(unittest.TestCase):
    """Cobre os 8 subcomandos do CLI, códigos de saída, dry-run e isolamento offline."""

    def test_cli_help_lists_all_subcommands(self) -> None:
        res = run_cli(["--help"])
        self.assertEqual(res.returncode, 0, res.stderr)
        for subcmd in (
            "run-daily",
            "parse-gmail",
            "scan",
            "evaluate",
            "verify-cv",
            "ats-check",
            "crm",
            "recover",
        ):
            self.assertIn(subcmd, res.stdout)
        assert_zero_travessao(res.stdout, "cli --help")

    def test_offline_guard_blocks_external_urls_and_allows_localhost(self) -> None:
        with mock.patch.dict(os.environ, {"AUTOMACAO_VAGAS_OFFLINE": "1"}):
            with self.assertRaises(RuntimeError):
                default_http_fetcher("https://boards-api.greenhouse.io/v1/boards/acme/jobs")

            with LocalMockApiServer() as srv:
                status, body = default_http_fetcher(f"{srv.base_url}/gupy/api/v1/jobs")
                self.assertEqual(status, 200)
                self.assertIn("Pagamentos Bahia", body)

    def test_config_isolates_reports_dir_under_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resolved = Path(tmp).resolve()
            with mock.patch.dict(os.environ, {"AUTOMACAO_VAGAS_DATA_DIR": tmp}, clear=False):
                os.environ.pop("AUTOMACAO_VAGAS_REPORTS_DIR", None)
                cfg = load_config()
                self.assertEqual(cfg.reports_dir, resolved / "relatorios")

    def test_evaluate_valid_and_invalid_inputs(self) -> None:
        with TempDataWorkspace() as ws:
            strong_job = fixture_path("job_strong_java.json")
            res = run_cli(["--json", "evaluate", "--job-file", str(strong_job)], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            self.assertGreaterEqual(payload["fit_score"], 75)
            self.assertEqual(payload["tier"], "forte")
            assert_zero_travessao(res.stdout, "evaluate stdout")

            # Modo texto PT-BR por argumentos inline
            res_inline = run_cli(
                [
                    "evaluate",
                    "--title",
                    "Desenvolvedor Java Senior",
                    "--company",
                    "Acme BR",
                    "--description",
                    "Java 17 Spring Boot PostgreSQL Docker RabbitMQ CLT",
                    "--work-model",
                    "remote",
                    "--contract-type",
                    "CLT",
                    "--location",
                    "Brasil",
                    "--glassdoor",
                    "4.2",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(res_inline.returncode, 0, res_inline.stderr)
            self.assertIn("Avaliação de fit", res_inline.stdout)
            assert_zero_travessao(res_inline.stdout, "evaluate inline stdout")

            # JSON corrompido -> exit != 0
            corrupt = fixture_path("corrupt_job.json")
            res_corrupt = run_cli(["evaluate", "--job-file", str(corrupt)], data_dir=ws.root)
            self.assertNotEqual(res_corrupt.returncode, 0)

            # Arquivo ausente -> exit != 0
            res_missing = run_cli(
                ["evaluate", "--job-file", str(ws.root / "inexistente.json")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res_missing.returncode, 0)

    def test_verify_cv_and_ats_check_exit_codes(self) -> None:
        with TempDataWorkspace() as ws:
            cv_ok = fixture_path("cv_valid_6y.txt")
            res_ok = run_cli(["verify-cv", "--cv-text", str(cv_ok)], data_dir=ws.root)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertIn("APROVADO", res_ok.stdout)
            assert_zero_travessao(res_ok.stdout, "verify-cv ok")

            for bad_fixture in ("cv_invalid_7y.txt", "cv_invalid_aws.txt", "cv_invalid_travessao.txt"):
                res_bad = run_cli(
                    ["verify-cv", "--cv-text", str(fixture_path(bad_fixture))],
                    data_dir=ws.root,
                )
                self.assertEqual(res_bad.returncode, 1, bad_fixture)
                self.assertIn("REPROVADO", res_bad.stdout)

            res_missing_cv = run_cli(
                ["verify-cv", "--cv-text", str(ws.root / "missing.txt")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res_missing_cv.returncode, 0)

            ats_ok = fixture_path("ats_resume_valid.txt")
            res_ats_ok = run_cli(
                ["ats-check", "--input", str(ats_ok), "--keywords", "Java,Spring Boot"],
                data_dir=ws.root,
            )
            self.assertEqual(res_ats_ok.returncode, 0, res_ats_ok.stderr)
            self.assertIn("APROVADO", res_ats_ok.stdout)

            ats_bad = fixture_path("ats_resume_poor.txt")
            res_ats_bad = run_cli(["ats-check", "--input", str(ats_bad)], data_dir=ws.root)
            self.assertEqual(res_ats_bad.returncode, 1)

            res_ats_missing = run_cli(
                ["ats-check", "--input", str(ws.root / "missing_ats.txt")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res_ats_missing.returncode, 0)

    def test_parse_gmail_and_scan_with_mock_server(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_dump = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)

            res_gmail = run_cli(
                ["parse-gmail", "--input", str(gmail_dump), "--compact"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res_gmail.returncode, 0, res_gmail.stderr)
            self.assertIn("EMAILS=1 UNIQUE=3 NEW=3", res_gmail.stdout)
            assert_zero_travessao(res_gmail.stdout, "parse-gmail")

            res_missing = run_cli(
                ["parse-gmail", "--input", str(ws.root / "nao_existe.html")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res_missing.returncode, 0)

            res_scan = run_cli(
                ["--json", "scan", "--sources", "ats,gupy,hn", "--check-liveness", "--save"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res_scan.returncode, 0, res_scan.stderr)
            scan_data = parse_json_from_output(res_scan.stdout)
            self.assertTrue(scan_data["ok"])
            self.assertGreater(scan_data["eligible_count"], 0)
            self.assertGreater(len(ws.read_seen()["seen"]), 0)

            res_bad_src = run_cli(
                ["scan", "--sources", "fonte_invalida"],
                data_dir=ws.root,
            )
            self.assertNotEqual(res_bad_src.returncode, 0)

            bad_wl = ws.root / "bad_watchlist.json"
            bad_wl.write_text("{json_invalido", encoding="utf-8")
            res_bad_wl = run_cli(
                ["scan", "--sources", "ats", "--watchlist", str(bad_wl)],
                data_dir=ws.root,
            )
            self.assertEqual(res_bad_wl.returncode, 1)

    def test_crm_subcommands_and_recover(self) -> None:
        with TempDataWorkspace() as ws:
            res_ev = run_cli(
                [
                    "--json",
                    "crm",
                    "add-event",
                    "--job-id",
                    "9001001",
                    "--company",
                    "Acme Brasil",
                    "--event-type",
                    "entrevista_tecnica",
                    "--status",
                    "agendada",
                    "--notes",
                    "Entrevista Java Spring",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(res_ev.returncode, 0, res_ev.stderr)

            res_list = run_cli(
                ["--json", "crm", "list", "--company", "Acme"],
                data_dir=ws.root,
            )
            self.assertEqual(res_list.returncode, 0, res_list.stderr)
            self.assertEqual(len(parse_json_from_output(res_list.stdout)["events"]), 1)

            res_cnt = run_cli(
                [
                    "crm",
                    "add-contact",
                    "--company",
                    "Acme Brasil",
                    "--name",
                    "Maria Recrutadora",
                    "--role",
                    "Tech Recruiter",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(res_cnt.returncode, 0, res_cnt.stderr)

            res_cnt_list = run_cli(["--json", "crm", "list-contacts"], data_dir=ws.root)
            self.assertEqual(len(parse_json_from_output(res_cnt_list.stdout)["contacts"]), 1)

            res_q = run_cli(
                [
                    "crm",
                    "add-question",
                    "--question",
                    "Como funciona transação no Spring?",
                    "--skill-tags",
                    "java,spring",
                    "--company",
                    "Acme Brasil",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(res_q.returncode, 0, res_q.stderr)

            res_q_list = run_cli(
                ["--json", "crm", "list-questions", "--skill-tag", "java"],
                data_dir=ws.root,
            )
            self.assertEqual(len(parse_json_from_output(res_q_list.stdout)["questions"]), 1)

            res_up = run_cli(
                ["crm", "upskill", "--job-file", str(fixture_path("job_dealbreaker_aws.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(res_up.returncode, 0, res_up.stderr)
            self.assertIn("Plano de Upskill", res_up.stdout)
            assert_zero_travessao(res_up.stdout, "crm upskill")

            # Corrompe seen_jobs.json e tracker.csv e valida recover
            ws.seen_path.write_text("{corrompido", encoding="utf-8")
            ws.tracker_path.write_text("col1;col2\n", encoding="utf-8")
            res_rec = run_cli(["--json", "recover"], data_dir=ws.root)
            self.assertEqual(res_rec.returncode, 0, res_rec.stderr)
            rec_data = parse_json_from_output(res_rec.stdout)
            self.assertGreaterEqual(rec_data["recovered_count"], 2)

    def test_run_daily_dry_run_and_persisted_e2e(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_dump = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)

            # 1. Dry-run não deve mutar seen_jobs.json nem criar daily.jsonl
            res_dry = run_cli(
                [
                    "--json",
                    "run-daily",
                    "--sources",
                    "ats,gupy",
                    "--gmail-input",
                    str(gmail_dump),
                    "--check-liveness",
                    "--dry-run",
                    "--report-date",
                    "2026-12-15",
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res_dry.returncode, 0, res_dry.stderr)
            dry_payload = parse_json_from_output(res_dry.stdout)
            self.assertTrue(dry_payload["dry_run"])
            self.assertEqual(ws.read_seen()["seen"], {})
            self.assertFalse((ws.root / "daily.jsonl").exists())
            self.assertEqual(list(ws.reports_dir.glob("*.md")), [])

            # 2. Execução real persiste seen_jobs.json, relatório e daily.jsonl
            res_real = run_cli(
                [
                    "run-daily",
                    "--sources",
                    "ats,gupy",
                    "--gmail-input",
                    str(gmail_dump),
                    "--check-liveness",
                    "--report-date",
                    "2026-12-15",
                ],
                use_env_data_dir=True,
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res_real.returncode, 0, res_real.stderr)
            assert_zero_travessao(res_real.stdout, "run-daily stdout")

            seen = ws.read_seen()["seen"]
            self.assertGreater(len(seen), 0)
            report_file = ws.reports_dir / "2026-12-15-automacao-vagas.md"
            self.assertTrue(report_file.exists())
            report_text = report_file.read_text(encoding="utf-8")
            assert_zero_travessao(report_text, "run-daily report")
            self.assertIn("Relatório Unificado de Busca de Vagas", report_text)

            daily_jsonl = ws.root / "daily.jsonl"
            self.assertTrue(daily_jsonl.exists())
            lines = [json.loads(ln) for ln in daily_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            self.assertGreater(lines[0]["qualified_count"], 0)

            # 3. Segunda execução deve deduplicar tudo
            res_second = run_cli(
                [
                    "--json",
                    "run-daily",
                    "--sources",
                    "ats,gupy",
                    "--gmail-input",
                    str(gmail_dump),
                    "--report-date",
                    "2026-12-15",
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res_second.returncode, 0, res_second.stderr)
            second_payload = parse_json_from_output(res_second.stdout)
            self.assertEqual(second_payload["metrics"]["total_jobs"], 0)
            self.assertGreater(second_payload["metrics"]["dedup_skipped"], 0)


if __name__ == "__main__":
    unittest.main()
