"""Testes unitários para scripts/automacao_vagas/filters.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import AppConfig, load_config  # noqa: E402
from scripts.automacao_vagas.filters import evaluate_eligibility, filter_jobs  # noqa: E402
from scripts.automacao_vagas.models import JobPosting  # noqa: E402


def _make_config(blocklist: tuple[str, ...] = ("Empresa Bloqueada SA",)) -> AppConfig:
    base = load_config(data_dir=tempfile.gettempdir())
    return AppConfig(
        workspace_root=base.workspace_root,
        data_dir=base.data_dir,
        seen_jobs_path=base.seen_jobs_path,
        tracker_path=base.tracker_path,
        watchlist_path=base.watchlist_path,
        radar_path=base.radar_path,
        crm_path=base.crm_path,
        daily_metrics_path=base.daily_metrics_path,
        reports_dir=base.reports_dir,
        company_block_list=blocklist,
    )


def _valid_java_job(**overrides: object) -> JobPosting:
    defaults: dict[str, object] = {
        "id": "job-1",
        "title": "Desenvolvedor Backend Java Spring Boot Pleno",
        "company": "Pagamentos Bahia",
        "url": "https://exemplo.com/vaga/1",
        "source": "gupy",
        "location": "Brasil (Remoto)",
        "remote_type": "remote",
        "employment_type": "CLT",
        "glassdoor_rating": 4.2,
        "age_days": 3,
        "description": "Java 21, Spring Boot, PostgreSQL, RabbitMQ, Docker. Contratação CLT.",
    }
    defaults.update(overrides)
    return JobPosting(**defaults)  # type: ignore[arg-type]


class TestFilters(unittest.TestCase):
    """Valida todas as regras eliminatórias permanentes."""

    def setUp(self) -> None:
        self.cfg = _make_config()
        self.ref_date = date(2026, 12, 15)

    def test_valid_java_remote_clt_passes(self) -> None:
        res = evaluate_eligibility(_valid_java_job(), config=self.cfg, reference_date=self.ref_date)
        self.assertTrue(res.passed, msg=f"Motivos inesperados: {res.reasons}")

    def test_salvador_hybrid_and_onsite_pass(self) -> None:
        job = _valid_java_job(location="Salvador, BA", remote_type="hybrid")
        res = evaluate_eligibility(job, config=self.cfg, reference_date=self.ref_date)
        self.assertTrue(res.passed, msg=res.reasons)

    def test_onsite_or_hybrid_outside_salvador_rejected(self) -> None:
        job = _valid_java_job(location="São Paulo, SP", remote_type="hybrid")
        res = evaluate_eligibility(job, config=self.cfg, reference_date=self.ref_date)
        self.assertFalse(res.passed)

    def test_blocklist_rejected(self) -> None:
        job = _valid_java_job(company="Empresa Bloqueada SA")
        res = evaluate_eligibility(job, config=self.cfg, reference_date=self.ref_date)
        self.assertFalse(res.passed)

    def test_glassdoor_rating_boundary(self) -> None:
        ok = evaluate_eligibility(_valid_java_job(glassdoor_rating=3.0), config=self.cfg)
        bad = evaluate_eligibility(_valid_java_job(glassdoor_rating=2.99), config=self.cfg)
        self.assertTrue(ok.passed)
        self.assertFalse(bad.passed)
        self.assertIn("2.99", bad.reasons[0])

    def test_age_days_and_published_at_boundary(self) -> None:
        ok_14 = evaluate_eligibility(_valid_java_job(age_days=14), config=self.cfg)
        bad_15 = evaluate_eligibility(_valid_java_job(age_days=15), config=self.cfg)
        self.assertTrue(ok_14.passed)
        self.assertFalse(bad_15.passed)

        old_pub = _valid_java_job(age_days=None, published_at="2026-11-01T10:00:00Z")
        res_pub = evaluate_eligibility(old_pub, config=self.cfg, reference_date=self.ref_date)
        self.assertFalse(res_pub.passed)

    def test_pj_only_rejected_but_clt_or_pj_allowed(self) -> None:
        pj_only = _valid_java_job(
            employment_type="PJ",
            description="Atuação em Java Spring Boot. Contratação somente PJ.",
        )
        both = _valid_java_job(
            employment_type="CLT/PJ",
            description="Atuação em Java Spring Boot. CLT ou PJ.",
        )
        self.assertFalse(evaluate_eligibility(pj_only, config=self.cfg).passed)
        self.assertTrue(evaluate_eligibility(both, config=self.cfg).passed)

    def test_junior_fullstack_and_leadership_rejected(self) -> None:
        for bad_title in (
            "Desenvolvedor Java Júnior",
            "Estágio em Desenvolvimento Java",
            "Desenvolvedor Fullstack Java + React",
            "Frontend React Developer",
            "Tech Lead Java",
            "Engineering Manager",
            "Líder Técnico Java",
        ):
            res = evaluate_eligibility(_valid_java_job(title=bad_title), config=self.cfg)
            self.assertFalse(res.passed, msg=f"Deveria recusar: {bad_title}")

    def test_remote_foreign_location_rejected(self) -> None:
        for loc in ("United States", "London, UK", "Lisboa, Portugal"):
            job = _valid_java_job(location=loc, remote_type="remote")
            res = evaluate_eligibility(job, config=self.cfg)
            self.assertFalse(res.passed, msg=f"Deveria recusar remoto estrangeiro: {loc}")

    def test_mandatory_fluent_english_rejected(self) -> None:
        job = _valid_java_job(description="Java Spring Boot CLT. Inglês fluente obrigatório.")
        self.assertFalse(evaluate_eligibility(job, config=self.cfg).passed)

        optional = _valid_java_job(description="Java Spring Boot CLT. Inglês avançado desejável.")
        self.assertTrue(evaluate_eligibility(optional, config=self.cfg).passed)

    def test_aws_mandatory_rejected_optional_warned(self) -> None:
        mandatory = _valid_java_job(
            description="Java Spring Boot CLT. Experiência sólida em AWS obrigatória."
        )
        res_m = evaluate_eligibility(mandatory, config=self.cfg)
        self.assertFalse(res_m.passed)

        optional = _valid_java_job(
            description="Java Spring Boot CLT. Conhecimento em AWS é diferencial."
        )
        res_o = evaluate_eligibility(optional, config=self.cfg)
        self.assertTrue(res_o.passed)
        self.assertTrue(len(res_o.warnings) > 0)

        tag_aws = _valid_java_job(tags=["java", "aws"])
        res_t = evaluate_eligibility(tag_aws, config=self.cfg)
        self.assertTrue(res_t.passed)
        self.assertTrue(len(res_t.warnings) > 0)

    def test_non_java_stack_rejected_and_filter_jobs_batch(self) -> None:
        for title, desc in (
            ("Backend Rust / Go Engineer", "Rust, Go, PostgreSQL. CLT."),
            ("Desenvolvedor C# .NET", "C#, .NET Core, SQL Server. CLT."),
            ("Backend Node.js Developer", "Node.js, Express, NestJS, JavaScript. CLT."),
        ):
            bad_job = _valid_java_job(id="non-java", title=title, description=desc)
            self.assertFalse(
                evaluate_eligibility(bad_job, config=self.cfg, reference_date=self.ref_date).passed,
                msg=f"Deveria recusar stack: {title}",
            )

        rust_job = _valid_java_job(
            id="rust-1",
            title="Backend Rust / Go Engineer",
            description="Rust, Go, PostgreSQL. CLT.",
        )
        ok_job = _valid_java_job(id="java-1")
        accepted, results = filter_jobs([ok_job, rust_job], config=self.cfg, reference_date=self.ref_date)
        self.assertEqual([j.id for j in accepted], ["java-1"])
        self.assertEqual(len(results), 2)
        self.assertFalse(results[1].passed)


if __name__ == "__main__":
    unittest.main()
