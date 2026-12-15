"""Testes unitários para scripts/automacao_vagas/crm.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import AppConfig, load_config  # noqa: E402
from scripts.automacao_vagas.crm import (  # noqa: E402
    add_crm_contact,
    add_crm_event,
    add_question_entry,
    build_upskill_report,
    list_crm_contacts,
    list_crm_events,
    list_question_bank,
    load_crm_data,
)
from scripts.automacao_vagas.models import JobPosting  # noqa: E402
from scripts.automacao_vagas.state import upsert_tracker_row  # noqa: E402


class TestCrm(unittest.TestCase):
    """Valida eventos de CRM, contatos, banco de perguntas e relatório de upskill."""

    def _cfg(self, tmp: str) -> AppConfig:
        cfg = load_config(data_dir=tmp, reports_dir=Path(tmp) / "relatorios")
        cfg.ensure_directories()
        return cfg

    def test_events_contacts_and_question_bank_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)

            ev1 = add_crm_event(
                cfg,
                job_id="job-101",
                company="Pagamentos Bahia",
                event_type="applied",
                status="enviada",
                notes="Candidatura aprovada pelo usuário.",
            )
            add_crm_event(
                cfg,
                job_id="job-101",
                company="Pagamentos Bahia",
                event_type="interview_round",
                status="agendada",
                notes="Entrevista técnica com time de pagamentos.",
            )
            self.assertTrue(ev1.event_id.startswith("evt-"))
            self.assertEqual(len(list_crm_events(cfg)), 2)
            self.assertEqual(len(list_crm_events(cfg, event_type="interview_round")), 1)
            self.assertEqual(len(list_crm_events(cfg, company="pagamentos")), 2)

            add_crm_contact(
                cfg,
                company="Pagamentos Bahia",
                name="Marina Costa",
                role="Tech Recruiter",
                channel="LinkedIn",
            )
            self.assertEqual(len(list_crm_contacts(cfg, company="bahia")), 1)
            self.assertEqual(len(list_crm_contacts(cfg, company="outra")), 0)

            add_question_entry(
                cfg,
                question="Como você garante idempotência no consumo de filas RabbitMQ?",
                skill_tags=["rabbitmq", "java", "pagamentos"],
                company="Pagamentos Bahia",
                stage="technical_test",
                answer_notes="Chave de idempotência persistida + DLQ.",
            )
            self.assertEqual(len(list_question_bank(cfg, skill_tag="RabbitMQ")), 1)
            self.assertEqual(len(list_question_bank(cfg, skill_tag="kafka")), 0)

            raw_crm = load_crm_data(cfg)
            self.assertIn("updated_at", raw_crm)
            self.assertEqual(len(raw_crm["events"]), 2)

    def test_build_upskill_report_targeted_and_aggregated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)

            target = JobPosting(
                id="up-1",
                title="Desenvolvedor Backend Java Sênior",
                company="Fintech Nacional",
                url="https://exemplo.com/up-1",
                source="greenhouse",
                description=(
                    "Java 17, Spring Boot, PostgreSQL, RabbitMQ, Kafka, AWS, "
                    "Terraform, OpenTelemetry e inglês técnico."
                ),
            )
            targeted = build_upskill_report(cfg, target_job=target)
            self.assertEqual(targeted["mode"], "direcionado")
            skills = [g["skill"] for g in targeted["gaps"]]
            self.assertIn("AWS", skills)
            self.assertIn("Kafka", skills)
            self.assertNotIn("\u2014", targeted["markdown"])

            upsert_tracker_row(
                cfg,
                {
                    "id": "tr-1",
                    "company": "Banco Digital",
                    "title": "Java Pleno",
                    "notes": "Pede Kafka e inglês técnico.",
                },
            )
            aggregated = build_upskill_report(cfg)
            self.assertEqual(aggregated["mode"], "agregado")
            agg_skills = [g["skill"] for g in aggregated["gaps"]]
            self.assertIn("AWS", agg_skills)
            self.assertIn("Kafka", agg_skills)
            self.assertNotIn("\u2014", aggregated["markdown"])

    def test_corrupted_crm_fallback_dedup_and_empty_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)

            # 0-byte tracker não deve quebrar build_upskill_report
            cfg.tracker_path.write_text("", encoding="utf-8")
            empty_up = build_upskill_report(cfg)
            self.assertEqual(empty_up["mode"], "agregado")

            # target_job com travessão e quebra de linha deve ser sanitizado
            dirty_job = JobPosting(
                id="up-dirty",
                title="Java \u2014 Backend\nPleno",
                company="Empresa\r\nTeste",
                url="https://exemplo.com/up-dirty",
                source="gupy",
                description="Java Spring Boot AWS",
            )
            dirty_res = build_upskill_report(cfg, target_job=dirty_job)
            self.assertNotIn("\u2014", dirty_res["source"])
            self.assertNotIn("\n", dirty_res["source"])
            self.assertNotIn("\r", dirty_res["source"])

            # JSON corrompido sem backup retorna estrutura vazia
            cfg.crm_path.write_text("{corrupted", encoding="utf-8")
            loaded = load_crm_data(cfg)
            self.assertEqual(loaded["events"], [])
            self.assertEqual(loaded["contacts"], [])
            self.assertEqual(loaded["question_bank"], [])

            # Campos null em JSON são tratados com segurança
            cfg.crm_path.write_text('{"events": null, "contacts": null, "question_bank": null}', encoding="utf-8")
            loaded_null = load_crm_data(cfg)
            self.assertEqual(loaded_null["events"], [])

            # Deduplicação de contatos e perguntas
            add_crm_contact(cfg, company="Fintech A", name="Ana Silva", role="Recruiter")
            add_crm_contact(cfg, company=" fintech a ", name=" ana silva ", role="Lead Recruiter")
            self.assertEqual(len(list_crm_contacts(cfg)), 1)
            self.assertEqual(list_crm_contacts(cfg)[0]["role"], "Lead Recruiter")

            add_question_entry(cfg, question="O que é idempotência?", skill_tags=["java"], company="Fintech A")
            add_question_entry(cfg, question=" o que é idempotência? ", skill_tags=["rabbitmq"], company=" fintech a ")
            qb = list_question_bank(cfg)
            self.assertEqual(len(qb), 1)
            self.assertEqual(set(qb[0]["skill_tags"]), {"java", "rabbitmq"})


if __name__ == "__main__":
    unittest.main()
