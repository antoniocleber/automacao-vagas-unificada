"""Tier 1: Cobertura funcional por area (>= 5 testes por area principal)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.e2e_automacao_vagas.helpers import (
    LocalMockApiServer,
    TempDataWorkspace,
    assert_daily_jsonl_contract,
    assert_report_ptbr_and_clean,
    assert_seen_jobs_contract,
    assert_tracker_csv_contract,
    assert_zero_travessao,
    fixture_path,
    parse_json_from_output,
    run_cli,
)


class TestTier1ParseGmail(unittest.TestCase):
    def test_parse_gmail_extracts_valid_cards_and_strips_mso(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            self.assertEqual(payload["emails_read"], 1)
            self.assertEqual(payload["unique_jobs"], 3)
            self.assertNotIn("Comentario Outlook MSO ignorado", res.stdout)

    def test_parse_gmail_compact_output_format(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html")), "--compact"],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("EMAILS=1", res.stdout)
            self.assertIn("UNIQUE=3", res.stdout)
            self.assertIn("NEW=3", res.stdout)
            self.assertIn("9001001", res.stdout)

    def test_parse_gmail_json_output_includes_expected_fields(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            self.assertGreaterEqual(payload["new_jobs_count"], 1)
            first = payload["new_jobs"][0]
            for field in ("job_id", "company", "title", "location", "url"):
                self.assertIn(field, first)
                self.assertTrue(str(first[field]).strip(), f"Campo vazio: {field}")

    def test_parse_gmail_deduplicates_against_seen_jobs(self) -> None:
        with TempDataWorkspace() as ws:
            ws.write_seen(
                {
                    "seen": {
                        "9001001": {
                            "title": "Desenvolvedor Backend Java Senior",
                            "company": "Acme Brasil",
                            "url": "https://www.glassdoor.com.br/job-listing/j?jl=9001001",
                            "first_seen": "2026-12-10",
                            "fit": 80,
                            "status": "reviewed",
                            "glassdoor": 4.2,
                            "reason": "ja visto",
                            "source": "glassdoor_gmail",
                        }
                    }
                }
            )
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            returned_ids = {j["job_id"] for j in payload["new_jobs"]}
            self.assertNotIn("9001001", returned_ids)
            self.assertEqual(payload["new_jobs_count"], 2)

    def test_parse_gmail_deduplicates_against_tracker_companies(self) -> None:
        with TempDataWorkspace() as ws:
            ws.write_tracker(
                [
                    {
                        "id": "trk-1",
                        "company": "JaVisto Tecnologia",
                        "title": "Outro Cargo",
                        "url": "https://example.invalid/1",
                        "source": "manual",
                        "fit": "78",
                        "status": "applied",
                        "applied_date": "2026-12-01",
                        "salary_info": "",
                        "notes": "",
                    }
                ]
            )
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            returned_companies = {j["company"] for j in payload["new_jobs"]}
            self.assertNotIn("JaVisto Tecnologia", returned_companies)


class TestTier1ScanLivenessFilters(unittest.TestCase):
    def test_scan_ats_sources_collects_jobs_from_mock_server(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(len(srv.requests_log) > 0, "Nenhuma requisicao HTTP recebida pelo mock server.")
            self.assertIn("Acme Brasil", res.stdout)

    def test_scan_gupy_source_collects_brasil_jobs(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            res = run_cli(
                ["scan", "--sources", "gupy"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(any("/gupy/" in r["clean_path"] for r in srv.requests_log))
            self.assertIn("Pagamentos Bahia", res.stdout)

    def test_scan_hn_algolia_collects_radar_candidates(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            res = run_cli(
                ["scan", "--sources", "hn"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(any("/hn/" in r["clean_path"] for r in srv.requests_log))
            self.assertIn("Fintech Sul", res.stdout)

    def test_scan_respects_limit_flag(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats,gupy", "--limit", "1"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            seen = assert_seen_jobs_contract(ws.seen_path)
            self.assertGreaterEqual(len(seen["seen"]), 1, "Esperado ao menos 1 vaga processada com --limit 1.")
            self.assertLessEqual(len(seen["seen"]), 1)

    def test_scan_filters_blocklist_and_marks_liveness(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.write_blocklist(["Empresa Bloqueada SA"])
            res = run_cli(
                ["scan", "--sources", "gupy"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("Empresa Bloqueada SA", res.stdout)
            self.assertIn("Pagamentos Bahia", res.stdout)


class TestTier1EvaluateScoring(unittest.TestCase):
    def test_evaluate_strong_java_spring_reaches_75_plus(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_strong_java.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", -1)))
            self.assertGreaterEqual(score, 75, f"Score esperado >= 75, obtido {score}: {data}")

    def test_evaluate_borderline_job_in_65_74_band(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_borderline.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", -1)))
            self.assertGreaterEqual(score, 65, f"Score borderline esperado >= 65: {data}")
            self.assertLessEqual(score, 74, f"Score borderline esperado <= 74: {data}")

    def test_evaluate_low_fit_job_below_65(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_low_fit.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", 100)))
            self.assertLess(score, 65, f"Score esperado < 65: {data}")

    def test_evaluate_cli_inline_args_without_job_file(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                [
                    "evaluate",
                    "--title",
                    "Desenvolvedor Backend Java Spring Boot",
                    "--company",
                    "Acme Brasil",
                    "--description",
                    "Vaga CLT remota no Brasil com Java 21, Spring Boot, PostgreSQL, Docker, JUnit e Git.",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", -1)))
            self.assertGreaterEqual(score, 75)

    def test_evaluate_detects_dealbreaker_aws_required(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_dealbreaker_aws.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            output_lower = res.stdout.lower()
            self.assertIn("aws", output_lower)
            data = parse_json_from_output(res.stdout)
            deal_breakers = data.get("deal_breakers") or data.get("dealbreakers") or []
            self.assertTrue(bool(deal_breakers), f"Deal-breaker AWS nao sinalizado: {data}")


class TestTier1VerifyCvAtsCheck(unittest.TestCase):
    def test_verify_cv_valid_6y_java_passes(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_valid_6y.txt"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_verify_cv_rejects_over_6y_experience(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_invalid_7y.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "CV com 7 anos deveria falhar na validacao.")

    def test_verify_cv_rejects_aws_experience_gt_zero(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_invalid_aws.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "CV com experiencia em AWS > 0 deveria falhar.")

    def test_verify_cv_rejects_travessao(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_invalid_travessao.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "CV contendo travessao U+2014 deveria falhar.")

    def test_ats_check_valid_resume_text_passes(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["ats-check", "--input", str(fixture_path("ats_resume_valid.txt"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(len(res.stdout.strip()) > 0)


class TestTier1CrmRecoverRunDaily(unittest.TestCase):
    def test_crm_add_event_and_list_persists_timeline(self) -> None:
        with TempDataWorkspace() as ws:
            add_res = run_cli(
                [
                    "crm",
                    "add-event",
                    "--company",
                    "Acme Brasil",
                    "--title",
                    "Desenvolvedor Backend Java Senior",
                    "--stage",
                    "entrevista_tecnica",
                    "--notes",
                    "Conversa tecnica agendada",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)
            list_res = run_cli(["crm", "list"], data_dir=ws.root)
            self.assertEqual(list_res.returncode, 0, list_res.stderr)
            self.assertIn("Acme Brasil", list_res.stdout)

    def test_crm_upskill_generates_gap_report(self) -> None:
        with TempDataWorkspace() as ws:
            ws.write_tracker(
                [
                    {
                        "id": "trk-1",
                        "company": "Acme Brasil",
                        "title": "Desenvolvedor Backend Java Senior",
                        "url": "https://example.invalid/1",
                        "source": "ats",
                        "fit": "82",
                        "status": "reviewed",
                        "applied_date": "",
                        "salary_info": "",
                        "notes": "Pede Kafka e Kubernetes",
                    }
                ]
            )
            res = run_cli(["crm", "upskill"], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(len(res.stdout.strip()) > 0)
            assert_zero_travessao(res.stdout, "saida crm upskill")

    def test_recover_validates_and_repairs_state_files(self) -> None:
        with TempDataWorkspace() as ws:
            ws.copy_fixture("corrupt_seen_jobs.json", "seen_jobs.json")
            res = run_cli(["recover"], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            assert_seen_jobs_contract(ws.seen_path)
            assert_tracker_csv_contract(ws.tracker_path)

    def test_run_daily_dry_run_generates_output_without_corrupting_tracker(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_file = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)
            report_path = ws.reports_dir / "2026-12-15-automacao-vagas.md"
            res = run_cli(
                [
                    "run-daily",
                    "--gmail-input",
                    str(gmail_file),
                    "--output",
                    str(report_path),
                    "--dry-run",
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(ws.read_tracker(), [])
            self.assertEqual(ws.read_seen()["seen"], {}, "Modo --dry-run nao deve mutar seen_jobs.json.")
            self.assertTrue(bool((res.stdout + res.stderr).strip()), "Modo --dry-run deve produzir saida.")

    def test_run_daily_generates_ptbr_report_and_daily_jsonl(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_file = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)
            report_path = ws.reports_dir / "2026-12-15-automacao-vagas.md"
            res = run_cli(
                [
                    "run-daily",
                    "--gmail-input",
                    str(gmail_file),
                    "--output",
                    str(report_path),
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            assert_report_ptbr_and_clean(report_path, expected_companies=["Acme Brasil"])
            assert_daily_jsonl_contract(ws.root)
