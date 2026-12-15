"""Tier 3: Fluxos combinados entre funcionalidades (pairwise e multi-etapas)."""

from __future__ import annotations

import unittest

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


class TestTier3CrossFeatureFlows(unittest.TestCase):
    def test_flow_parse_gmail_filter_dedup_score_run_daily_report(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_file = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)
            parsed = run_cli(
                ["parse-gmail", "--input", str(gmail_file)],
                data_dir=ws.root,
            )
            self.assertEqual(parsed.returncode, 0, parsed.stderr)
            report_path = ws.reports_dir / "daily-cross.md"
            daily = run_cli(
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
            self.assertEqual(daily.returncode, 0, daily.stderr)
            assert_report_ptbr_and_clean(report_path, expected_companies=["Acme Brasil"])
            assert_daily_jsonl_contract(ws.root)
            seen = assert_seen_jobs_contract(ws.seen_path)
            self.assertGreaterEqual(len(seen["seen"]), 1)

    def test_flow_scan_liveness_dedup_to_crm(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            scan_res = run_cli(
                ["scan", "--sources", "ats,gupy"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(scan_res.returncode, 0, scan_res.stderr)
            assert_seen_jobs_contract(ws.seen_path)

            crm_add = run_cli(
                [
                    "crm",
                    "add-event",
                    "--company",
                    "Acme Brasil",
                    "--title",
                    "Desenvolvedor Backend Java Senior",
                    "--stage",
                    "triagem",
                    "--notes",
                    "Vaga ativa confirmada via scan",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(crm_add.returncode, 0, crm_add.stderr)
            crm_list = run_cli(["crm", "list"], data_dir=ws.root)
            self.assertEqual(crm_list.returncode, 0, crm_list.stderr)
            self.assertIn("Acme Brasil", crm_list.stdout)

    def test_flow_evaluate_verify_cv_ats_check_to_crm(self) -> None:
        with TempDataWorkspace() as ws:
            eval_res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_strong_java.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(eval_res.returncode, 0, eval_res.stderr)
            eval_data = parse_json_from_output(eval_res.stdout)
            self.assertGreaterEqual(int(eval_data.get("score", eval_data.get("fit", 0))), 75)

            cv_res = run_cli(
                ["verify-cv", "--cv-text", str(fixture_path("cv_valid_6y.txt"))],
                data_dir=ws.root,
            )
            self.assertEqual(cv_res.returncode, 0, cv_res.stderr)

            ats_res = run_cli(
                ["ats-check", "--input", str(fixture_path("ats_resume_valid.txt"))],
                data_dir=ws.root,
            )
            self.assertEqual(ats_res.returncode, 0, ats_res.stderr)

            crm_res = run_cli(
                [
                    "crm",
                    "add-event",
                    "--company",
                    "Acme Brasil",
                    "--title",
                    "Desenvolvedor Backend Java Spring Boot Pleno/Senior",
                    "--stage",
                    "pronto_para_aprovacao",
                    "--notes",
                    "CV verificado e ATS aprovado",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(crm_res.returncode, 0, crm_res.stderr)

    def test_flow_corrupt_state_recover_then_dedup(self) -> None:
        with TempDataWorkspace() as ws:
            ws.copy_fixture("corrupt_seen_jobs.json", "seen_jobs.json")
            ws.copy_fixture("corrupt_tracker.csv", "job_search_tracker.csv")

            rec = run_cli(["recover"], data_dir=ws.root)
            self.assertEqual(rec.returncode, 0, rec.stderr)
            assert_seen_jobs_contract(ws.seen_path)
            assert_tracker_csv_contract(ws.tracker_path)

            parsed = run_cli(
                ["parse-gmail", "--input", str(fixture_path("glassdoor_alerts_sample.html"))],
                data_dir=ws.root,
            )
            self.assertEqual(parsed.returncode, 0, parsed.stderr)
            payload = parse_json_from_output(parsed.stdout)
            self.assertGreaterEqual(payload["new_jobs_count"], 1)

    def test_flow_idempotent_double_run_daily(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_file = ws.prepare_gmail_fixture("glassdoor_alerts_sample.html", srv.base_url)
            r1 = ws.reports_dir / "run1.md"
            r2 = ws.reports_dir / "run2.md"

            res1 = run_cli(
                [
                    "run-daily",
                    "--gmail-input",
                    str(gmail_file),
                    "--output",
                    str(r1),
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res1.returncode, 0, res1.stderr)
            seen_1 = assert_seen_jobs_contract(ws.seen_path)["seen"]
            first_seen_1 = {k: v["first_seen"] for k, v in seen_1.items()}
            tracker_1 = assert_tracker_csv_contract(ws.tracker_path)

            res2 = run_cli(
                [
                    "run-daily",
                    "--gmail-input",
                    str(gmail_file),
                    "--output",
                    str(r2),
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            seen_2 = assert_seen_jobs_contract(ws.seen_path)["seen"]
            first_seen_2 = {k: v["first_seen"] for k, v in seen_2.items()}
            tracker_2 = assert_tracker_csv_contract(ws.tracker_path)

            self.assertEqual(first_seen_1, first_seen_2, "Segunda execucao nao deve alterar chaves nem first_seen em seen_jobs.json.")
            self.assertEqual(len(tracker_1), len(tracker_2), "Segunda execucao nao deve duplicar linhas em job_search_tracker.csv.")
            assert_daily_jsonl_contract(ws.root)

    def test_flow_crm_add_event_followed_by_upskill_and_list(self) -> None:
        with TempDataWorkspace() as ws:
            ws.write_tracker(
                [
                    {
                        "id": "trk-10",
                        "company": "BetaPay",
                        "title": "Engenheiro Backend Java",
                        "url": "https://example.invalid/10",
                        "source": "lever",
                        "fit": "72",
                        "status": "reviewed",
                        "applied_date": "",
                        "salary_info": "",
                        "notes": "Requer Kafka e observability",
                    }
                ]
            )
            add_res = run_cli(
                [
                    "crm",
                    "add-event",
                    "--company",
                    "BetaPay",
                    "--title",
                    "Engenheiro Backend Java",
                    "--stage",
                    "estudo_lacunas",
                    "--notes",
                    "Revisar Kafka",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)

            upskill_res = run_cli(["crm", "upskill"], data_dir=ws.root)
            self.assertEqual(upskill_res.returncode, 0, upskill_res.stderr)
            assert_zero_travessao(upskill_res.stdout, "upskill cross-feature")

            list_res = run_cli(["crm", "list"], data_dir=ws.root)
            self.assertEqual(list_res.returncode, 0, list_res.stderr)
            self.assertIn("BetaPay", list_res.stdout)

    def test_flow_evaluate_passes_but_verify_cv_blocks_invalid_cvs(self) -> None:
        with TempDataWorkspace() as ws:
            eval_res = run_cli(
                ["evaluate", "--job-file", str(fixture_path("job_strong_java.json"))],
                data_dir=ws.root,
            )
            self.assertEqual(eval_res.returncode, 0, eval_res.stderr)
            eval_data = parse_json_from_output(eval_res.stdout)
            self.assertGreaterEqual(int(eval_data.get("score", eval_data.get("fit", 0))), 75)

            for invalid_cv in ("cv_invalid_7y.txt", "cv_invalid_aws.txt", "cv_invalid_travessao.txt"):
                cv_res = run_cli(
                    ["verify-cv", "--cv-text", str(fixture_path(invalid_cv))],
                    data_dir=ws.root,
                )
                self.assertNotEqual(
                    cv_res.returncode,
                    0,
                    f"Propagacao de falha esperada: {invalid_cv} deveria bloquear fluxo apos evaluate.",
                )
