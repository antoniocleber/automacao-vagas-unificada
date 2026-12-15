"""Testes unitários para scripts/automacao_vagas/scoring.py."""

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
from scripts.automacao_vagas.models import JobPosting  # noqa: E402
from scripts.automacao_vagas.scoring import _clamp, score_job, score_jobs  # noqa: E402


def _make_config() -> AppConfig:
    return load_config(data_dir=tempfile.gettempdir())


def _job(**overrides: object) -> JobPosting:
    defaults: dict[str, object] = {
        "id": "sc-1",
        "title": "Desenvolvedor Backend Java Spring Boot Pleno",
        "company": "Fintech Pagamentos Brasil",
        "url": "https://exemplo.com/vaga/sc-1",
        "source": "gupy",
        "location": "Brasil (Remoto)",
        "remote_type": "remote",
        "employment_type": "CLT",
        "glassdoor_rating": 4.3,
        "age_days": 2,
        "salary_min": 10000,
        "salary_max": 13000,
        "description": (
            "Atuação em sistemas distribuídos de pagamentos e fintech. "
            "Stack: Java 17, Spring Boot, Spring Security, Spring Data, JPA, Hibernate, "
            "REST, microsserviços, RabbitMQ, PostgreSQL, SQL Server, JUnit 5, Mockito, "
            "Testcontainers, Docker, Gradle, OpenAPI, Kubernetes, GitLab CI, Datadog. "
            "Contratação CLT, 100% remoto."
        ),
    }
    defaults.update(overrides)
    return JobPosting(**defaults)  # type: ignore[arg-type]


class TestScoring(unittest.TestCase):
    """Valida pontuação determinística, tiers, personas e integração com filtros."""

    def setUp(self) -> None:
        self.cfg = _make_config()
        self.ref_date = date(2026, 12, 15)

    def test_strong_java_spring_job_scores_forte(self) -> None:
        res = score_job(_job(), config=self.cfg, reference_date=self.ref_date)
        self.assertTrue(res.eligible)
        self.assertGreaterEqual(res.fit_score, 75)
        self.assertEqual(res.tier, "forte")
        self.assertEqual(
            set(res.persona_scores.keys()),
            {"ats", "recruiter", "hiring_manager", "market_benchmarker"},
        )
        for val in res.persona_scores.values():
            self.assertGreaterEqual(val, 0)
            self.assertLessEqual(val, 100)
        self.assertNotIn("\u2014", res.notes)

    def test_ineligible_job_returns_zero_descarte(self) -> None:
        junior = _job(id="sc-jr", title="Desenvolvedor Java Júnior")
        res = score_job(junior, config=self.cfg, reference_date=self.ref_date)
        self.assertFalse(res.eligible)
        self.assertEqual(res.fit_score, 0)
        self.assertEqual(res.tier, "descarte")
        self.assertEqual(res.persona_scores, {})
        self.assertTrue(len(res.reasons) >= 1)

    def test_underpaid_job_penalized_below_borderline_or_lower_score(self) -> None:
        base_res = score_job(
            _job(
                id="sc-ok",
                title="Desenvolvedor Java",
                description="Java, Spring Boot, SQL. Contratação CLT.",
                salary_min=None,
                salary_max=None,
                glassdoor_rating=3.2,
            ),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        low_salary_res = score_job(
            _job(
                id="sc-low",
                title="Desenvolvedor Java",
                description="Java, Spring Boot, SQL. Contratação CLT.",
                salary_min=4000,
                salary_max=5500,
                glassdoor_rating=3.2,
            ),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertLess(low_salary_res.fit_score, base_res.fit_score)
        self.assertTrue(
            any("abaixo do piso" in r.lower() for r in low_salary_res.reasons),
            msg=low_salary_res.reasons,
        )

    def test_aws_desirable_applies_penalty_and_note(self) -> None:
        without_aws = score_job(_job(id="no-aws"), config=self.cfg, reference_date=self.ref_date)
        with_aws = score_job(
            _job(
                id="with-aws",
                description=_job().description + " Conhecimento em AWS é diferencial.",
            ),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertLess(with_aws.fit_score, without_aws.fit_score)
        self.assertTrue(any("aws" in r.lower() for r in with_aws.reasons))

    def test_score_jobs_batch_and_determinism(self) -> None:
        jobs = [_job(id="a"), _job(id="b", title="Frontend React Developer")]
        first = score_jobs(jobs, config=self.cfg, reference_date=self.ref_date)
        second = score_jobs(jobs, config=self.cfg, reference_date=self.ref_date)
        self.assertEqual([r.to_dict() for r in first], [r.to_dict() for r in second])
        self.assertEqual(first[0].tier, "forte")
        self.assertEqual(first[1].tier, "descarte")

    def test_half_up_rounding_and_salary_edge_cases(self) -> None:
        self.assertEqual(_clamp(64.5), 65)
        self.assertEqual(_clamp(74.5), 75)

        min_only_low = score_job(
            _job(id="min-low", salary_min=6000, salary_max=None, glassdoor_rating=3.2),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertLess(min_only_low.persona_scores["market_benchmarker"], 60)

        min_only_mid = score_job(
            _job(id="min-mid", salary_min=8000, salary_max=None, glassdoor_rating=3.2),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertEqual(min_only_mid.persona_scores["market_benchmarker"], 68 + 8 + 12)

        high_max = score_job(
            _job(id="high-max", salary_min=7000, salary_max=12000, glassdoor_rating=3.2),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertEqual(high_max.persona_scores["market_benchmarker"], 68 + 8 + 20)

        inverted = score_job(
            _job(id="inv", salary_min=13000, salary_max=10000, glassdoor_rating=3.2),
            config=self.cfg,
            reference_date=self.ref_date,
        )
        self.assertEqual(inverted.persona_scores["market_benchmarker"], 68 + 8 + 20)


if __name__ == "__main__":
    unittest.main()
