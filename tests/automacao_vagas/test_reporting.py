"""Testes unitários para scripts/automacao_vagas/reporting.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import AppConfig, load_config  # noqa: E402
from scripts.automacao_vagas.models import (  # noqa: E402
    EvaluationResult,
    FilterResult,
    JobPosting,
    LivenessResult,
)
from scripts.automacao_vagas.reporting import generate_daily_report  # noqa: E402


class TestReporting(unittest.TestCase):
    """Valida geração de relatório diário Markdown sem travessão e telemetria JSONL."""

    def _cfg(self, tmp: str) -> AppConfig:
        cfg = load_config(data_dir=tmp, reports_dir=Path(tmp) / "relatorios")
        cfg.ensure_directories()
        return cfg

    def test_generate_daily_report_and_jsonl_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            rep_date = date(2026, 12, 15)

            strong_job = JobPosting(
                id="rep-1",
                title="Desenvolvedor Backend Java Spring Boot Pleno \u2014 Pagamentos",
                company="Fintech Bahia",
                url="https://exemplo.com/vaga/rep-1",
                source="gupy",
                location="Brasil (Remoto)",
                remote_type="remote",
                employment_type="CLT",
                glassdoor_rating=4.4,
                age_days=1,
                salary_min=11000,
                salary_max=14000,
                description=(
                    "Java 17, Spring Boot, Spring Security, JPA, Hibernate, REST, "
                    "microsserviços, RabbitMQ, PostgreSQL, JUnit, Mockito, Docker. CLT."
                ),
            )
            dead_job = JobPosting(
                id="rep-2",
                title="Desenvolvedor Java Pleno",
                company="Empresa Encerrada",
                url="https://exemplo.com/vaga/rep-2",
                source="lever",
                location="Brasil (Remoto)",
                remote_type="remote",
                employment_type="CLT",
                description="Java Spring Boot CLT.",
            )
            junior_job = JobPosting(
                id="rep-3",
                title="Desenvolvedor Java Júnior",
                company="Startup X",
                url="https://exemplo.com/vaga/rep-3",
                source="greenhouse",
                location="Brasil (Remoto)",
                remote_type="remote",
                employment_type="CLT",
                description="Java Spring Boot CLT.",
            )

            liveness = [
                LivenessResult(url=strong_job.url, alive=True, status_code=200),
                LivenessResult(url=dead_job.url, alive=False, status_code=404, reason="HTTP 404"),
            ]

            report_path, metrics = generate_daily_report(
                jobs=[strong_job, dead_job, junior_job],
                liveness_results=liveness,
                dedup_skipped=4,
                config=cfg,
                report_date=rep_date,
                limitations=["Portal externo com rate limit temporário."],
            )

            self.assertTrue(report_path.exists())
            self.assertEqual(report_path.name, "2026-12-15-automacao-vagas.md")
            content = report_path.read_text(encoding="utf-8")

            self.assertNotIn("\u2014", content)
            self.assertIn("title: \"Relatório Unificado de Busca de Vagas: 15/12/2026\"", content)
            self.assertIn("# Relatório Unificado de Busca de Vagas: 15/12/2026", content)
            self.assertIn("## Resumo Quantitativo", content)
            self.assertIn("## Vagas Qualificadas", content)
            self.assertIn("## Vagas Descartadas", content)
            self.assertIn("## Limitações e Próximos Passos", content)
            self.assertIn("Fintech Bahia", content)
            self.assertIn("Empresa Encerrada", content)
            self.assertIn("aprovação humana", content.lower())

            self.assertEqual(metrics["total_jobs"], 3)
            self.assertEqual(metrics["dedup_skipped"], 4)
            self.assertEqual(metrics["qualified_count"], 1)
            self.assertEqual(metrics["discarded_count"], 2)

            jsonl_lines = cfg.daily_metrics_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(jsonl_lines), 1)
            parsed = json.loads(jsonl_lines[0])
            self.assertEqual(parsed["date"], "2026-12-15")
            self.assertEqual(parsed["qualified_count"], 1)

    def test_datetime_report_date_filter_override_and_jsonl_newline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            cfg.daily_metrics_path.parent.mkdir(parents=True, exist_ok=True)
            cfg.daily_metrics_path.write_text('{"date": "2026-12-14"}', encoding="utf-8")

            job = JobPosting(
                id="rep-dt",
                title="Backend Java",
                company="Empresa Y",
                url="https://exemplo.com/vaga|1\n\u2014",
                source="gupy",
                description="Java Spring Boot CLT",
            )
            ev = EvaluationResult(
                job_id=job.id,
                dedup_key=job.dedup_key(),
                fit_score=85,
                tier="forte",
                eligible=True,
                reasons=["Forte"],
            )
            fr = FilterResult(
                job_id=job.id,
                dedup_key=job.dedup_key(),
                passed=False,
                reasons=["Reprovado no filtro."],
            )
            report_path, metrics = generate_daily_report(
                jobs=[job],
                evaluations=[ev],
                filter_results=[fr],
                config=cfg,
                report_date=datetime(2026, 12, 16, 9, 30),  # type: ignore[arg-type]
                limitations=["Limitação \u2014 com\nquebra"],
            )
            self.assertEqual(report_path.name, "2026-12-16-automacao-vagas.md")
            self.assertEqual(metrics["qualified_count"], 0)
            self.assertEqual(metrics["discarded_count"], 1)

            jsonl_lines = cfg.daily_metrics_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(jsonl_lines), 2)
            self.assertEqual(json.loads(jsonl_lines[0])["date"], "2026-12-14")
            self.assertEqual(json.loads(jsonl_lines[1])["date"], "2026-12-16")


if __name__ == "__main__":
    unittest.main()
