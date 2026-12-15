"""Tier 4: Cenarios reais de ponta a ponta e conformidade do workspace."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

from tests.e2e_automacao_vagas.helpers import (
    ROOT_DIR,
    WORKSPACE_CLI_PATH,
    LocalMockApiServer,
    TempDataWorkspace,
    assert_daily_jsonl_contract,
    assert_report_ptbr_and_clean,
    assert_seen_jobs_contract,
    assert_tracker_csv_contract,
    assert_zero_travessao,
    fixture_path,
    run_cli,
)


class TestTier4RealWorldScenarios(unittest.TestCase):
    def test_e2e_morning_routine_ats_plus_glassdoor_full_pipeline(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            ws.write_blocklist(["Empresa Bloqueada SA"])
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
            assert_report_ptbr_and_clean(
                report_path,
                expected_companies=["Acme Brasil"],
                excluded_terms=["Empresa Bloqueada SA"],
            )
            assert_daily_jsonl_contract(ws.root)
            assert_seen_jobs_contract(ws.seen_path)
            assert_tracker_csv_contract(ws.tracker_path)

    def test_e2e_all_candidates_blocked_or_inactive_produces_clean_report(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.write_watchlist(
                [
                    {
                        "name": "Acme Brasil",
                        "ats": "greenhouse",
                        "slug": "acme-br",
                        "api_url": f"{srv.base_url}/greenhouse/acme-br/jobs",
                        "glassdoor": 4.2,
                    }
                ]
            )
            ws.write_blocklist(["Acme Brasil", "Pagamentos Bahia", "Empresa Bloqueada SA"])
            report_path = ws.reports_dir / "2026-12-15-vazio.md"

            res = run_cli(
                [
                    "run-daily",
                    "--gmail-input",
                    str(fixture_path("glassdoor_alerts_empty.html")),
                    "--output",
                    str(report_path),
                ],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            assert_report_ptbr_and_clean(
                report_path,
                excluded_terms=["Acme Brasil", "Pagamentos Bahia", "Empresa Bloqueada SA"],
            )
            assert_daily_jsonl_contract(ws.root)

    def test_e2e_mixed_eligibility_gates_and_no_auto_apply(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            gmail_file = ws.prepare_gmail_fixture("glassdoor_alerts_boundary.html", srv.base_url)
            report_path = ws.reports_dir / "2026-12-15-gates.md"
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
            seen = assert_seen_jobs_contract(ws.seen_path)
            self.assertGreaterEqual(len(seen["seen"]), 1, "Esperado ao menos 1 vaga registrada em seen_jobs.json.")
            for entry in seen["seen"].values():
                self.assertNotEqual(str(entry.get("status", "")).lower(), "auto_submitted")
            rows = assert_tracker_csv_contract(ws.tracker_path)
            # Nenhuma vaga deve ser marcada como enviada automaticamente sem aprovacao humana
            for row in rows:
                self.assertNotEqual(row.get("status", "").lower(), "auto_submitted")
            assert_report_ptbr_and_clean(
                report_path,
                excluded_terms=["Empresa Nota Baixa", "Empresa Vaga Antiga"],
            )
            assert_daily_jsonl_contract(ws.root)

    def test_e2e_recovery_after_crash_then_daily_run(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            ws.copy_fixture("corrupt_seen_jobs.json", "seen_jobs.json")
            ws.copy_fixture("corrupt_tracker.csv", "job_search_tracker.csv")

            rec = run_cli(["recover"], data_dir=ws.root)
            self.assertEqual(rec.returncode, 0, rec.stderr)

            report_path = ws.reports_dir / "2026-12-15-pos-recover.md"
            daily = run_cli(
                ["run-daily", "--output", str(report_path)],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(daily.returncode, 0, daily.stderr)
            assert_report_ptbr_and_clean(report_path)
            assert_daily_jsonl_contract(ws.root)
            assert_seen_jobs_contract(ws.seen_path)

    def test_e2e_multi_provider_scan_and_crm_tracking(self) -> None:
        with LocalMockApiServer() as srv, TempDataWorkspace() as ws:
            ws.configure_mock_watchlist(srv.base_url)
            scan_res = run_cli(
                ["scan", "--sources", "ats,gupy,hn"],
                data_dir=ws.root,
                mock_base_url=srv.base_url,
            )
            self.assertEqual(scan_res.returncode, 0, scan_res.stderr)
            paths = [r["clean_path"] for r in srv.get_requests_log()]
            self.assertTrue(
                any(p.startswith(("/greenhouse/", "/lever/", "/ashby/", "/workable/")) for p in paths),
                f"Esperado request para provedor ATS no log: {paths}",
            )
            self.assertTrue(any(p.startswith("/gupy/") for p in paths), f"Esperado request para Gupy no log: {paths}")
            self.assertTrue(any(p.startswith("/hn/") for p in paths), f"Esperado request para HN no log: {paths}")

            crm_res = run_cli(
                [
                    "crm",
                    "add-event",
                    "--company",
                    "CloudBR",
                    "--title",
                    "Senior Java Backend Engineer",
                    "--stage",
                    "aguardando_aprovacao",
                    "--notes",
                    "Aguardando revisao humana antes de aplicar",
                ],
                data_dir=ws.root,
            )
            self.assertEqual(crm_res.returncode, 0, crm_res.stderr)
            list_res = run_cli(["crm", "list"], data_dir=ws.root)
            self.assertEqual(list_res.returncode, 0, list_res.stderr)
            self.assertIn("CloudBR", list_res.stdout)


class TestTier4WorkspaceCompliance(unittest.TestCase):
    def test_workspace_cli_lint_exits_zero(self) -> None:
        if not WORKSPACE_CLI_PATH.exists():
            self.skipTest("Repositório standalone sem scripts/workspace_cli.py")
        res = subprocess.run(
            [sys.executable, str(WORKSPACE_CLI_PATH), "lint"],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("RELATÓRIO DE LINT", res.stdout)

    def test_zero_travessao_in_test_infra_and_suite_docs(self) -> None:
        for doc in [ROOT_DIR / "TEST_INFRA.md", ROOT_DIR / "README.md", *sorted((ROOT_DIR / "docs").glob("*.md"))]:
            if doc.exists():
                assert_zero_travessao(doc.read_text(encoding="utf-8"), doc.name)

        suite_dir = ROOT_DIR / "tests" / "e2e_automacao_vagas"
        for py_file in sorted(suite_dir.glob("*.py")):
            assert_zero_travessao(py_file.read_text(encoding="utf-8"), py_file.name)

    def test_zero_pii_secrets_and_windows_paths_in_suite(self) -> None:
        suite_dir = ROOT_DIR / "tests" / "e2e_automacao_vagas"
        targets = [
            *([ROOT_DIR / "TEST_INFRA.md"] if (ROOT_DIR / "TEST_INFRA.md").exists() else []),
            *([ROOT_DIR / "README.md"] if (ROOT_DIR / "README.md").exists() else []),
            *sorted((ROOT_DIR / "docs").glob("*.md")),
            *sorted(suite_dir.rglob("*.py")),
            *sorted(suite_dir.rglob("*.txt")),
            *sorted(suite_dir.rglob("*.json")),
            *sorted(suite_dir.rglob("*.html")),
            *sorted(suite_dir.rglob("*.xml")),
        ]
        secret_patterns = [
            re.compile(r"C:\\\\?Users\\\\", re.IGNORECASE),
            re.compile(r"sk-[A-Za-z0-9]{20,}"),
            re.compile(r"ghp_[A-Za-z0-9]{20,}"),
            re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
        ]
        for path in targets:
            content = path.read_text(encoding="utf-8", errors="replace")
            for pat in secret_patterns:
                self.assertIsNone(
                    pat.search(content),
                    f"Padrao proibido ({pat.pattern}) encontrado em {path.relative_to(ROOT_DIR)}",
                )
