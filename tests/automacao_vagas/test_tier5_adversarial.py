"""Testes adversariais Tier 5 (White-Box Hardening) para automacao_vagas."""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.automacao_vagas.ats_check import check_ats_readability
from scripts.automacao_vagas.config import AppConfig, load_config
from scripts.automacao_vagas.fact_check import verify_cv_facts
from scripts.automacao_vagas.filters import evaluate_eligibility
from scripts.automacao_vagas.liveness import _is_valid_http_url, check_liveness
from scripts.automacao_vagas.models import FilterResult, JobPosting, LivenessResult
from scripts.automacao_vagas.providers.ats_public import _strip_html as ats_strip_html
from scripts.automacao_vagas.providers.base import default_http_fetcher
from scripts.automacao_vagas.providers.glassdoor_gmail import (
    _parse_salary_bounds,
    clean_html_lines,
)
from scripts.automacao_vagas.providers.gupy import GupyProvider
from scripts.automacao_vagas.providers.hn_algolia import (
    _clean_comment_text,
    _extract_stack_evidence,
)
from scripts.automacao_vagas.reporting import _sanitize_url, generate_daily_report
from scripts.automacao_vagas.scoring import score_job
from scripts.automacao_vagas.state import (
    _salvage_seen_entries,
    load_tracker_rows,
    upsert_tracker_row,
)
from scripts.automacao_vagas_cli import main as cli_main


def _make_config(tmp_dir: Path, blocklist: tuple[str, ...] = ()) -> AppConfig:
    return AppConfig(
        workspace_root=tmp_dir,
        data_dir=tmp_dir / "data",
        seen_jobs_path=tmp_dir / "data" / "seen_jobs.json",
        tracker_path=tmp_dir / "data" / "job_search_tracker.csv",
        watchlist_path=tmp_dir / "data" / "company_watchlist.json",
        radar_path=tmp_dir / "data" / "radar_candidates.json",
        crm_path=tmp_dir / "data" / "crm_events.json",
        daily_metrics_path=tmp_dir / "data" / "daily.jsonl",
        reports_dir=tmp_dir / "relatorios",
        company_block_list=blocklist,
    )


class TestTier5FiltersAdversarial(unittest.TestCase):
    """Testes adversariais para filters.py."""

    def test_country_prefix_with_non_salvador_hybrid_city_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            for loc in (
                "Brasil - Sao Paulo (Hibrido)",
                "Brazil, Campinas - Hibrido",
                "BR / Rio de Janeiro (Hybrid)",
                "LATAM - Buenos Aires (Hybrid)",
            ):
                job = JobPosting(
                    id="j-hyb",
                    title="Desenvolvedor Java Pleno",
                    company="Empresa Teste",
                    url="https://example.com/j-hyb",
                    source="manual",
                    location=loc,
                    remote_type="hybrid",
                    employment_type="CLT",
                    description="Java 17 e Spring Boot.",
                )
                res = evaluate_eligibility(job, config=cfg)
                self.assertFalse(res.passed, f"Esperava rejeicao para localidade: {loc}")

            for generic_loc in ("Brasil (Hibrido)", "Brazil - Hybrid"):
                job = JobPosting(
                    id="j-gen",
                    title="Desenvolvedor Java Pleno",
                    company="Empresa Teste",
                    url="https://example.com/j-gen",
                    source="manual",
                    location=generic_loc,
                    remote_type="hybrid",
                    employment_type="CLT",
                    description="Java 17 e Spring Boot.",
                )
                res = evaluate_eligibility(job, config=cfg)
                self.assertTrue(res.passed, f"Esperava aprovacao com aviso para: {generic_loc}")
                self.assertTrue(any("híbrida sem cidade" in w.lower() for w in res.warnings))

    def test_blocklist_unicode_and_whitespace_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td), blocklist=("Técnica LTDA",))
            job = JobPosting(
                id="j-bl",
                title="Desenvolvedor Java",
                company="Tecnica   LTDA",
                url="https://example.com/j-bl",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Java e Spring Boot.",
            )
            res = evaluate_eligibility(job, config=cfg)
            self.assertFalse(res.passed)
            self.assertTrue(any("bloqueio" in r.lower() for r in res.reasons))

    def test_b2b_contractor_pj_and_negated_clt_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            cases = [
                ("B2B", "Desenvolvimento Java Spring Boot."),
                ("Contractor", "Desenvolvimento Java Spring Boot."),
                ("Pessoa Juridica", "Desenvolvimento Java Spring Boot."),
                ("", "Nao trabalhamos com CLT, apenas PJ. Java e Spring Boot."),
                ("", "Modelo de contratacao: Pessoa Jurídica. Java e Spring Boot."),
            ]
            for emp_type, desc in cases:
                job = JobPosting(
                    id="j-pj",
                    title="Desenvolvedor Java Pleno",
                    company="Empresa Teste",
                    url="https://example.com/j-pj",
                    source="manual",
                    location="Remoto - Brasil",
                    remote_type="remote",
                    employment_type=emp_type,
                    description=desc,
                )
                res = evaluate_eligibility(job, config=cfg)
                self.assertFalse(res.passed, f"Esperava rejeicao para emp='{emp_type}' desc='{desc}'")

    def test_foreign_us_location_and_title_not_bypassing_location(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            us_job = JobPosting(
                id="j-us",
                title="Java Backend Engineer",
                company="US Corp",
                url="https://example.com/j-us",
                source="manual",
                location="Remote - US",
                remote_type="remote",
                employment_type="CLT",
                description="Java and Spring Boot.",
            )
            self.assertFalse(evaluate_eligibility(us_job, config=cfg).passed)

            title_bypass = JobPosting(
                id="j-bypass",
                title="Projeto Salvador Acesso Remoto Java",
                company="Empresa SP",
                url="https://example.com/j-bypass",
                source="manual",
                location="Sao Paulo, SP",
                remote_type="onsite",
                employment_type="CLT",
                description="Java e Spring Boot presencial em SP.",
            )
            res = evaluate_eligibility(title_bypass, config=cfg)
            self.assertFalse(res.passed)

    def test_spring_2026_non_java_and_multiline_aws_mandatory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            spring_season = JobPosting(
                id="j-py",
                title="Python Backend Developer (Spring 2026)",
                company="Silver Spring Tech",
                url="https://example.com/j-py",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Python, FastAPI e PostgreSQL para turma Spring 2026.",
            )
            self.assertFalse(evaluate_eligibility(spring_season, config=cfg).passed)

            aws_bullets = JobPosting(
                id="j-aws-ml",
                title="Desenvolvedor Java Pleno",
                company="Empresa Cloud",
                url="https://example.com/j-aws-ml",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Requisitos obrigatorios:\n- Spring Boot\n- AWS\n- PostgreSQL",
            )
            res_aws = evaluate_eligibility(aws_bullets, config=cfg)
            self.assertFalse(res_aws.passed)
            self.assertTrue(any("aws" in r.lower() for r in res_aws.reasons))

            aws_optional_bullets = JobPosting(
                id="j-aws-opt",
                title="Desenvolvedor Java Pleno",
                company="Empresa Cloud",
                url="https://example.com/j-aws-opt",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Requisitos obrigatorios:\n- Spring Boot\n\nDiferenciais:\n- AWS",
            )
            res_opt = evaluate_eligibility(aws_optional_bullets, config=cfg)
            self.assertTrue(res_opt.passed)


class TestTier5ConfigStateLivenessAdversarial(unittest.TestCase):
    """Testes adversariais para config.py, state.py e liveness.py."""

    def test_blocklist_ignores_null_items(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            data_dir = tmp / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "company_block_list.json").write_text(
                json.dumps({"blocked": [None, "  ", "Empresa Ruim"]}),
                encoding="utf-8",
            )
            cfg = load_config(data_dir=data_dir, workspace_root=tmp)
            self.assertNotIn("None", cfg.company_block_list)
            self.assertEqual(cfg.company_block_list, ("Empresa Ruim",))

    def test_salvage_seen_entries_nested_dicts_and_braces_in_strings(self) -> None:
        corrupt_json = (
            '{"seen": {"job-1": {"title": "Dev Java {Spring}", "company": "Acme", '
            '"meta": {"nested": {"a": 1}}}, "job-2": {"title": "Truncated'
        )
        salvaged = _salvage_seen_entries(corrupt_json)
        self.assertIn("job-1", salvaged)
        self.assertEqual(salvaged["job-1"]["meta"]["nested"]["a"], 1)
        self.assertNotIn("job-2", salvaged)

    def test_tracker_preserves_non_empty_and_sanitizes_csv_formulas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            upsert_tracker_row(
                cfg,
                {
                    "id": "t-1",
                    "company": "Acme",
                    "title": "Dev Java",
                    "notes": "Entrevista tecnica",
                    "salary_info": "R$ 10.000",
                },
            )
            upsert_tracker_row(
                cfg,
                {
                    "id": "t-1",
                    "company": "Acme",
                    "title": "Dev Java",
                    "notes": "",
                    "salary_info": None,  # type: ignore[dict-item]
                },
            )
            rows = load_tracker_rows(cfg)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["notes"], "Entrevista tecnica")
            self.assertEqual(rows[0]["salary_info"], "R$ 10.000")

            upsert_tracker_row(
                cfg,
                {
                    "id": "t-2",
                    "company": "=CMD()",
                    "title": "+1+1",
                    "notes": "@SUM(A1)",
                    "salary_info": "-100",
                    "url": None,  # type: ignore[dict-item]
                },
            )
            raw_csv = cfg.tracker_path.read_text(encoding="utf-8")
            self.assertNotIn(",None,", raw_csv)
            parsed = list(csv.DictReader(io.StringIO(raw_csv)))
            row2 = [r for r in parsed if r["id"] == "t-2"][0]
            self.assertTrue(row2["company"].startswith("'="))
            self.assertTrue(row2["title"].startswith("'+"))
            self.assertTrue(row2["notes"].startswith("'@"))
            self.assertTrue(row2["salary_info"].startswith("'-"))
            self.assertEqual(row2["url"], "")

    def test_liveness_url_validation_rejects_missing_host_and_control_chars(self) -> None:
        self.assertFalse(_is_valid_http_url("http://:8080/vaga"))
        self.assertFalse(_is_valid_http_url("https://example.com/vaga\r\nX-Injected: 1"))
        self.assertFalse(_is_valid_http_url("https://example.com/vaga\x00"))
        self.assertTrue(_is_valid_http_url("https://example.com/vaga/123"))
        res = check_liveness("http://:8080/vaga")
        self.assertFalse(res.alive)


class TestTier5ProvidersAdversarial(unittest.TestCase):
    """Testes adversariais para providers."""

    def test_html_entity_encoded_script_and_tags_stripped(self) -> None:
        encoded = "&lt;script&gt;alert(1)&lt;/script&gt;&lt;p&gt;Vaga Java&lt;/p&gt;"
        self.assertEqual(ats_strip_html(encoded), "Vaga Java")
        self.assertEqual(_clean_comment_text(encoded), "Vaga Java")
        self.assertEqual(clean_html_lines(encoded), ["Vaga Java"])

        gupy_payload = json.dumps(
            {
                "data": [
                    {
                        "id": 99,
                        "name": "Dev Java",
                        "careerPageName": "Acme",
                        "jobUrl": "https://acme.gupy.io/jobs/99",
                        "description": "<script>evil()</script><p>Spring Boot</p>",
                    }
                ]
            }
        )
        prov = GupyProvider(fetcher=lambda *_: (200, gupy_payload))
        jobs = prov.fetch_jobs(query="Java")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].description, "Spring Boot")

    def test_default_http_fetcher_blocks_file_scheme_and_enforces_offline(self) -> None:
        with self.assertRaises(ValueError):
            default_http_fetcher("file:///etc/passwd")
        with self.assertRaises(ValueError):
            default_http_fetcher("ftp://example.com/file")
        with patch.dict(os.environ, {"AUTOMACAO_VAGAS_OFFLINE": "1"}):
            with self.assertRaises(RuntimeError):
                default_http_fetcher("https://example.com/api")

    def test_hn_stack_evidence_word_boundaries_and_glassdoor_percent_salary(self) -> None:
        ev = _extract_stack_evidence("Good engineers at Google using JavaScript and Spring Boot")
        self.assertNotIn("go", ev)
        self.assertNotIn("java", ev)
        self.assertIn("spring boot", ev)

        self.assertEqual(_parse_salary_bounds("100% CLT"), (None, None))
        self.assertEqual(_parse_salary_bounds("R$ 9.000 - R$ 12.000 (100% CLT)"), (9000, 12000))


class TestTier5FactCheckScoringAtsReportingCliAdversarial(unittest.TestCase):
    """Testes adversariais para fact_check, scoring, ats_check, reporting e CLI."""

    def test_fact_check_mongo_redis_delimiters_and_years_variants(self) -> None:
        for bad_mr in (
            "MongoDB: nivel avancado",
            "Redis: especialista",
            "MongoDB. Dominio completo",
        ):
            res = verify_cv_facts(bad_mr)
            self.assertFalse(res.passed, f"Esperava violacao para: {bad_mr}")

        for bad_years in (
            "7.5 anos de experiencia em Java",
            "84 meses de desenvolvimento backend",
            "+7 anos com Spring Boot",
            "6 anos+ de experiencia em Java",
            "Desenvolvedor Java (2018 - atual)",
            "Desenvolvedor Java (2018 - presente)",
        ):
            res = verify_cv_facts(bad_years)
            self.assertFalse(res.passed, f"Esperava violacao para: {bad_years}")

    def test_fact_check_aws_all_mentions_study_and_extra_services(self) -> None:
        mixed_line = "Sem experiencia em AWS; experiencia solida com EC2 e VPC."
        self.assertFalse(verify_cv_facts(mixed_line).passed)

        study_line = "Estudando fundamentos de AWS S3."
        self.assertTrue(verify_cv_facts(study_line).passed)

        for svc in (
            "VPC",
            "EBS",
            "EFS",
            "SES",
            "KMS",
            "API Gateway",
            "EventBridge",
            "Kinesis",
            "Cognito",
            "ECR",
            "CDK",
            "Aurora",
            "ElastiCache",
        ):
            res = verify_cv_facts(f"Experiencia em producao com {svc}.")
            self.assertFalse(res.passed, f"Esperava bloqueio AWS para servico: {svc}")

    def test_scoring_nfd_senior_and_ats_missing_long_txt_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            job_nfd = JobPosting(
                id="j-nfd",
                title="Desenvolvedor Java Se\u0302nior",
                company="Empresa Teste",
                url="https://example.com/j-nfd",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Java 17, Spring Boot, RabbitMQ, SQL Server.",
            )
            ev = score_job(job_nfd, config=cfg)
            self.assertTrue(any("pleno/sênior" in r.lower() for r in ev.reasons))

        long_missing_txt = "/caminho/muito/longo/" + ("subpasta/" * 12) + "curriculo_inexistente.txt"
        self.assertGreaterEqual(len(long_missing_txt), 100)
        ats_res = check_ats_readability(long_missing_txt)
        self.assertFalse(ats_res.passed)
        self.assertEqual(ats_res.extractor, "error:file_not_found")

    def test_reporting_never_leaks_blocked_company_and_sanitizes_url(self) -> None:
        self.assertEqual(
            _sanitize_url("https://example.com/vaga (1) test"),
            "https://example.com/vaga%20%281%29%20test",
        )
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td), blocklist=("Empresa Secreta LTDA",))
            blocked_job = JobPosting(
                id="b-1",
                title="Dev Java",
                company="Empresa   Secreta LTDA",
                url="https://example.com/dead",
                source="gupy",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description="Java e Spring Boot.",
            )
            fr = FilterResult(
                passed=False,
                reasons=["Empresa na lista de bloqueio: 'Empresa   Secreta LTDA'."],
                job_id="b-1",
                dedup_key=blocked_job.dedup_key(),
            )
            lr = LivenessResult(
                url="https://example.com/dead",
                alive=False,
                status_code=404,
                reason="Not Found",
            )
            report_path, _ = generate_daily_report(
                jobs=[blocked_job],
                filter_results=[fr],
                liveness_results=[lr],
                config=cfg,
            )
            content = report_path.read_text(encoding="utf-8")
            self.assertNotIn("Empresa   Secreta LTDA", content)
            self.assertNotIn("Empresa Secreta LTDA", content)

    def test_cli_validations_and_scan_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            data_dir = tmp / "data"
            reports_dir = tmp / "relatorios"
            empty_cv = tmp / "empty_cv.txt"
            empty_cv.write_text("   \n  ", encoding="utf-8")

            valid_cv = tmp / "valid_cv.txt"
            valid_cv.write_text(
                "Resumo\nDesenvolvedor Backend Java\nExperiencia\nJava e Spring Boot por 5 anos.\n"
                "Formacao\nSistemas\nHabilidades\nJava, Spring Boot\ncontato@example.com\n",
                encoding="utf-8",
            )

            rc_limit = cli_main(
                [
                    "--data-dir",
                    str(data_dir),
                    "--reports-dir",
                    str(reports_dir),
                    "run-daily",
                    "--limit",
                    "-1",
                ]
            )
            self.assertEqual(rc_limit, 1)

            rc_empty_cv = cli_main(["verify-cv", "--cv-text", str(empty_cv)])
            self.assertNotEqual(rc_empty_cv, 0)

            rc_pages = cli_main(
                ["ats-check", "--input", str(valid_cv), "--expected-pages", "0"]
            )
            self.assertNotEqual(rc_pages, 0)

            wl_path = tmp / "watchlist.json"
            wl_path.write_text("[]", encoding="utf-8")
            rc_dry = cli_main(
                [
                    "--data-dir",
                    str(data_dir),
                    "scan",
                    "--sources",
                    "ats",
                    "--watchlist",
                    str(wl_path),
                    "--dry-run",
                ]
            )
            self.assertEqual(rc_dry, 0)
            self.assertFalse((data_dir / "seen_jobs.json").exists())

    def test_ats_open_ended_date_periods_no_multicolumn_risk(self) -> None:
        cv_text = (
            "Resumo\nDesenvolvedor Backend Java\ncontato@example.com\n"
            "Experiencia\n"
            "MaxiFrota - Desenvolvedor Java          2022 - Atual\n"
            "Empresa Anterior - Backend          Jan 2021 - Presente\n"
            "Projeto Inicial - Java          2020 - Hoje\n"
            "Formacao\nSistemas de Informacao\n"
            "Habilidades\nJava, Spring Boot, PostgreSQL\n"
        )
        res = check_ats_readability(cv_text)
        self.assertTrue(res.passed)
        self.assertFalse(res.multicolumn_risk)

    def test_fact_check_maxifrota_multiline_section_beyond_two_lines(self) -> None:
        cv_text = (
            "MaxiFrota - Desenvolvedor Backend Java\n"
            "- Desenvolvimento de microsservicos em Java e Spring Boot.\n"
            "- Integracoes com RabbitMQ e SQL Server.\n"
            "- Uso diario de Claude Code para acelerar entregas.\n"
        )
        res = verify_cv_facts(cv_text)
        self.assertFalse(res.passed)
        self.assertTrue(any(v.rule == "maxifrota_ai_tool" for v in res.violations))

    def test_fact_check_mongo_redis_long_left_clause(self) -> None:
        line = "Proficiência em Java, Spring Boot, PostgreSQL e MongoDB."
        res = verify_cv_facts(line)
        self.assertFalse(res.passed)
        self.assertTrue(any(v.rule == "mongo_redis_familiarity_only" for v in res.violations))

    def test_filters_clt_suffix_negation_and_clt_only_after_pj_negation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            for desc in (
                "Contratacao apenas PJ (CLT nao disponivel). Java e Spring Boot.",
                "Regime PJ. CLT nao se aplica a esta vaga. Java e Spring Boot.",
            ):
                job_no_clt = JobPosting(
                    id="j-no-clt",
                    title="Desenvolvedor Java Pleno",
                    company="Empresa Teste",
                    url="https://example.com/j-no-clt",
                    source="manual",
                    location="Remoto - Brasil",
                    remote_type="remote",
                    employment_type="",
                    description=desc,
                )
                self.assertFalse(
                    evaluate_eligibility(job_no_clt, config=cfg).passed,
                    f"Esperava rejeicao para: {desc}",
                )

            job_clt_ok = JobPosting(
                id="j-clt-ok",
                title="Desenvolvedor Java Pleno",
                company="Empresa Teste",
                url="https://example.com/j-clt-ok",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="",
                description="Nao aceitamos PJ, somente CLT. Java 17 e Spring Boot.",
            )
            self.assertTrue(evaluate_eligibility(job_clt_ok, config=cfg).passed)

    def test_filters_mandatory_aws_long_block_beyond_250_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_config(Path(td))
            long_reqs = (
                "Requisitos obrigatorios:\n"
                "- Experiencia solida com Java 17, Spring Boot, Spring Security, Spring Data JPA e Hibernate.\n"
                "- Dominio de bancos relacionais PostgreSQL e SQL Server com modelagem e tuning de queries.\n"
                "- Vivencia com mensageria RabbitMQ, Docker, Kubernetes em pipelines CI/CD e testes com JUnit 5.\n"
                "- AWS em producao.\n\n"
                "Beneficios:\n- Vale refeicao\n"
            )
            job_aws = JobPosting(
                id="j-long-aws",
                title="Desenvolvedor Java Pleno",
                company="Empresa Cloud",
                url="https://example.com/j-long-aws",
                source="manual",
                location="Remoto - Brasil",
                remote_type="remote",
                employment_type="CLT",
                description=long_reqs,
            )
            res = evaluate_eligibility(job_aws, config=cfg)
            self.assertFalse(res.passed)
            self.assertTrue(any("aws" in r.lower() for r in res.reasons))

    def test_salvage_seen_entries_does_not_promote_nested_dict_from_truncated_parent(self) -> None:
        truncated = (
            '{"seen": {"job-ok": {"title": "Dev Java", "company": "Acme", "url": "https://ok"}, '
            '"job-trunc": {"meta": {"url": "https://nested-should-not-promote"}, "title": "Broken'
        )
        salvaged = _salvage_seen_entries(truncated)
        self.assertIn("job-ok", salvaged)
        self.assertNotIn("meta", salvaged)
        self.assertNotIn("job-trunc", salvaged)


if __name__ == "__main__":
    unittest.main()
