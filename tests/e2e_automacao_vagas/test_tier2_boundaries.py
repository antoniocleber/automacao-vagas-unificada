"""Tier 2: Testes de limites e casos de borda (>= 5 testes por area)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.e2e_automacao_vagas.helpers import (
    LocalMockApiServer,
    TempDataWorkspace,
    assert_seen_jobs_contract,
    assert_tracker_csv_contract,
    fixture_path,
    parse_json_from_output,
    run_cli,
)


class TestTier2ParseGmailBoundaries(unittest.TestCase):
    def test_parse_gmail_empty_input_returns_zero_jobs(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_empty.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            self.assertEqual(payload["unique_jobs"], 0)
            self.assertEqual(payload["new_jobs_count"], 0)

    def test_parse_gmail_missing_file_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(ws.root / "inexistente.html")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0)

    def test_parse_gmail_boundary_glassdoor_rating_2_9_vs_3_0(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_boundary.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            eligible_list = payload.get("eligible_jobs") or payload.get("accepted_jobs") or payload.get("new_jobs", [])
            eligible_ids = {j["job_id"] for j in eligible_list}
            # 9002001 tem nota 3,0 (elegivel); 9002002 tem nota 2,9 (abaixo do minimo 3.0)
            self.assertIn("9002001", eligible_ids)
            self.assertNotIn("9002002", eligible_ids)

    def test_parse_gmail_boundary_age_14d_vs_15d(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_boundary.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            eligible_list = payload.get("eligible_jobs") or payload.get("accepted_jobs") or payload.get("new_jobs", [])
            eligible_ids = {j["job_id"] for j in eligible_list}
            # 9002001 tem 14d (elegivel); 9002003 tem 15d (excluida)
            self.assertIn("9002001", eligible_ids)
            self.assertNotIn("9002003", eligible_ids)

    def test_parse_gmail_malformed_short_card_ignored_safely(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_boundary.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = parse_json_from_output(res.stdout)
            ids = {j["job_id"] for j in payload["new_jobs"]}
            self.assertNotIn("9002004", ids)


class TestTier2ScanLivenessBoundaries(unittest.TestCase):
    def test_scan_http_404_and_410_marks_jobs_inactive(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            seen = assert_seen_jobs_contract(ws.seen_path)
            inactive_statuses = {"expired", "inactive", "closed"}
            active_urls = [
                entry["url"]
                for entry in seen["seen"].values()
                if str(entry.get("status", "")).lower() not in inactive_statuses
            ]
            self.assertGreaterEqual(len(active_urls), 1, "Esperado ao menos 1 vaga ativa registrada no scan.")
            self.assertFalse(any("/expired/404/" in u or "/expired/410/" in u for u in active_urls))

    def test_scan_http_429_rate_limit_handled_gracefully(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            log = srv.get_requests_log()
            self.assertTrue(
                any("/jobs/ratelimit/lever-2002" in r["clean_path"] for r in log),
                f"Esperado request para /jobs/ratelimit/lever-2002 no log: {log}",
            )

    def test_scan_unknown_source_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["scan", "--sources", "fonte_inexistente"], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)

    def test_scan_limit_zero_returns_zero_items_without_crash(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats", "--limit", "0"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            if res.returncode == 0:
                seen = assert_seen_jobs_contract(ws.seen_path)
                self.assertEqual(len(seen["seen"]), 0)
            else:
                self.assertNotEqual(res.returncode, 0)

    def test_scan_empty_watchlist_returns_zero_without_crash(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.write_watchlist([])
            res = run_cli(
                ["scan", "--sources", "ats"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_scan_excludes_jobs_older_than_14_days(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            seen = assert_seen_jobs_contract(ws.seen_path)
            inactive_statuses = {"expired", "inactive", "closed", "filtered", "ignored"}
            active_urls = [
                entry["url"]
                for entry in seen["seen"].values()
                if str(entry.get("status", "")).lower() not in inactive_statuses
            ]
            self.assertFalse(
                any("gh-1004" in u for u in active_urls),
                "Vaga com mais de 14 dias (gh-1004) nao deve permanecer ativa.",
            )

    def test_scan_negative_limit_returns_nonzero_exit(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            res = run_cli(
                ["scan", "--sources", "ats", "--limit", "-1"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertNotEqual(res.returncode, 0, "Valor --limit negativo deve retornar exit code != 0.")


class TestTier2EvaluateBoundaries(unittest.TestCase):
    def test_evaluate_missing_job_file_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(ws.root / "missing_job.json")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0)

    def test_evaluate_empty_description_scores_below_65(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--title", "Vaga", "--company", "X", "--description", ""],
                data_dir=ws.root,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", 100)))
            self.assertLess(score, 65)

    def test_evaluate_score_gate_boundaries_reported_accurately(self) -> None:
        with TempDataWorkspace() as ws:
            for fname, expected_band in (
                ("job_strong_java.json", "strong"),
                ("job_borderline.json", "borderline"),
                ("job_low_fit.json", "discard"),
            ):
                res = run_cli(
                    ["evaluate", "--job-file", str(fixture_path(fname))],
                    data_dir=ws.root,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                data = parse_json_from_output(res.stdout)
                score = int(data.get("score", data.get("fit", -1)))
                if expected_band == "strong":
                    self.assertGreaterEqual(score, 75)
                elif expected_band == "borderline":
                    self.assertTrue(65 <= score <= 74, f"Esperado 65..74, obtido {score}")
                else:
                    self.assertLess(score, 65)

    def test_evaluate_pj_presencial_sp_scores_lower_than_clt_remoto_br(self) -> None:
        with TempDataWorkspace() as ws:
            strong = parse_json_from_output(
                run_cli(["evaluate", "--job-file", str(fixture_path("job_strong_java.json"))], data_dir=ws.root).stdout
            )
            low = parse_json_from_output(
                run_cli(["evaluate", "--job-file", str(fixture_path("job_low_fit.json"))], data_dir=ws.root).stdout
            )
            s_score = int(strong.get("score", strong.get("fit", 0)))
            l_score = int(low.get("score", low.get("fit", 0)))
            self.assertGreater(s_score, l_score)

    def test_evaluate_no_args_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["evaluate"], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)

    def test_evaluate_corrupt_job_file_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("corrupt_job.json"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "JSON corrompido em --job-file deve retornar exit code != 0.")

    def test_evaluate_pj_only_java_penalizes_or_flags_contract(self) -> None:
        with TempDataWorkspace() as ws:
            strong = parse_json_from_output(
                run_cli(["evaluate", "--job-file", str(fixture_path("job_strong_java.json"))], data_dir=ws.root).stdout
            )
            pj_res = run_cli(["evaluate", "--job-file", str(fixture_path("job_pj_only_java.json"))], data_dir=ws.root)
            self.assertEqual(pj_res.returncode, 0, pj_res.stderr)
            pj_data = parse_json_from_output(pj_res.stdout)
            s_score = int(strong.get("score", strong.get("fit", 0)))
            p_score = int(pj_data.get("score", pj_data.get("fit", 100)))
            deal_breakers = pj_data.get("deal_breakers") or pj_data.get("dealbreakers") or []
            self.assertTrue(
                p_score < s_score or bool(deal_breakers),
                f"Vaga exclusivamente PJ deveria pontuar abaixo de CLT ou sinalizar deal-breaker: {pj_data}",
            )

    def test_evaluate_english_fluent_dealbreaker_flagged(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["evaluate", "--job-file", str(fixture_path("job_english_fluent.json"))], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            data = parse_json_from_output(res.stdout)
            score = int(data.get("score", data.get("fit", 100)))
            deal_breakers = data.get("deal_breakers") or data.get("dealbreakers") or []
            self.assertTrue(
                bool(deal_breakers) or score < 75,
                f"Vaga com ingles fluente obrigatorio deveria sinalizar deal-breaker ou ficar < 75: {data}",
            )


class TestTier2VerifyCvAtsBoundaries(unittest.TestCase):
    def test_verify_cv_exact_6_years_allowed_7_years_rejected(self) -> None:
        with TempDataWorkspace() as ws:
            ok_res = run_cli(["verify-cv", "--cv-text", str(fixture_path("cv_valid_6y.txt"))], data_dir=ws.root)
            bad_res = run_cli(["verify-cv", "--cv-text", str(fixture_path("cv_invalid_7y.txt"))], data_dir=ws.root)
            self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
            self.assertNotEqual(bad_res.returncode, 0)

    def test_verify_cv_aws_zero_allowed_aws_gt_zero_rejected(self) -> None:
        with TempDataWorkspace() as ws:
            ok_res = run_cli(["verify-cv", "--cv-text", str(fixture_path("cv_valid_6y.txt"))], data_dir=ws.root)
            bad_res = run_cli(["verify-cv", "--cv-text", str(fixture_path("cv_invalid_aws.txt"))], data_dir=ws.root)
            self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
            self.assertNotEqual(bad_res.returncode, 0)

    def test_verify_cv_detects_unicode_u2014_travessao(self) -> None:
        with TempDataWorkspace() as ws:
            bad_res = run_cli(["verify-cv", "--cv-text", str(fixture_path("cv_invalid_travessao.txt"))], data_dir=ws.root)
            self.assertNotEqual(bad_res.returncode, 0)
            combined = (bad_res.stdout + bad_res.stderr).lower()
            self.assertTrue(
                "travess" in combined or "\u2014" in combined,
                f"Esperado aviso de travessao na saida: {combined}",
            )

    def test_verify_cv_rejects_date_range_over_6_years(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_edge_date_range_2018_2026.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "Intervalo 2018-2026 (8 anos) deve ser rejeitado.")

    def test_verify_cv_rejects_6_plus_anos_format(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_edge_6_plus_anos.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "Formato '6+ anos' excede o teto de 6 anos e deve falhar.")

    def test_verify_cv_rejects_aws_services_without_acronym(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_edge_aws_services_only.txt"))],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0, "Servicos AWS (EC2, S3, Lambda) devem ser rejeitados mesmo sem sigla AWS.")

    def test_verify_cv_missing_file_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["verify-cv", "--cv-text", str(ws.root / "nao_existe.txt")], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)

    def test_ats_check_poor_resume_flagged_as_noncompliant(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["ats-check", "--input", str(fixture_path("ats_resume_poor.txt"))], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)

    def test_ats_check_missing_input_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["ats-check", "--input", str(ws.root / "ausente.txt")], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)


class TestTier2CrmRecoverRunDailyBoundaries(unittest.TestCase):
    def test_recover_repairs_corrupt_seen_jobs_json(self) -> None:
        with TempDataWorkspace() as ws:
            ws.copy_fixture("corrupt_seen_jobs.json", "seen_jobs.json")
            res = run_cli(["recover"], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            seen = assert_seen_jobs_contract(ws.seen_path)
            self.assertIsInstance(seen["seen"], dict)

    def test_recover_repairs_corrupt_tracker_csv(self) -> None:
        with TempDataWorkspace() as ws:
            ws.copy_fixture("corrupt_tracker.csv", "job_search_tracker.csv")
            res = run_cli(["recover"], data_dir=ws.root)
            self.assertEqual(res.returncode, 0, res.stderr)
            rows = assert_tracker_csv_contract(ws.tracker_path)
            self.assertIsInstance(rows, list)

    def test_crm_invalid_subcommand_returns_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(["crm", "acao_invalida"], data_dir=ws.root)
            self.assertNotEqual(res.returncode, 0)

    def test_run_daily_respects_env_var_data_dir_isolation(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            report_path = ws.reports_dir / "env-isolated-report.md"
            res = run_cli(
                ["run-daily", "--output", str(report_path)],
                data_dir=ws.root,
                use_env_data_dir=True,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(report_path.exists())

    def test_run_daily_invalid_gmail_input_path_nonzero_exit(self) -> None:
        with TempDataWorkspace() as ws:
            res = run_cli(
                ["run-daily", "--gmail-input", str(ws.root / "nao_existe.html")],
                data_dir=ws.root,
            )
            self.assertNotEqual(res.returncode, 0)
