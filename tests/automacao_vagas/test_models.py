"""Testes unitários para scripts/automacao_vagas/models.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.models import (  # noqa: E402
    CrmEvent,
    EvaluationResult,
    FilterResult,
    JobPosting,
    LivenessResult,
    RadarCandidate,
)


class TestModels(unittest.TestCase):
    """Valida dataclasses e geração de chave de deduplicação."""

    def test_dedup_key_prefers_job_listing_id_from_url(self) -> None:
        job = JobPosting(
            id="ext-1",
            title="Desenvolvedor Java Senior",
            company="Acme Brasil",
            url="https://www.glassdoor.com.br/job-listing/j?jl=9001001&jobListingId=9001001",
            source="glassdoor_gmail",
        )
        self.assertEqual(job.dedup_key(), "9001001")

    def test_dedup_key_extracts_job_listing_id_from_id_or_raw(self) -> None:
        job_from_id = JobPosting(
            id="jobListingId=123456",
            title="Java Dev",
            company="Beta",
            url="https://exemplo.com/vaga",
            source="web",
        )
        self.assertEqual(job_from_id.dedup_key(), "123456")

        job_from_raw = JobPosting(
            id="abc",
            title="Java Dev",
            company="Beta",
            url="https://exemplo.com/vaga",
            source="web",
            raw={"jobListingId": "778899"},
        )
        self.assertEqual(job_from_raw.dedup_key(), "778899")

    def test_dedup_key_falls_back_to_normalized_company_and_title(self) -> None:
        job = JobPosting(
            id="gh-1001",
            title="  Desenvolvedor   Backend Java  ",
            company="  Pagamentos   Bahia ",
            url="https://boards.greenhouse.io/acme/jobs/1001",
            source="greenhouse",
        )
        self.assertEqual(job.dedup_key(), "pagamentos bahia||desenvolvedor backend java")

    def test_to_dict_for_all_dataclasses(self) -> None:
        job = JobPosting(
            id="1",
            title="Java Backend",
            company="Empresa X",
            url="https://exemplo.com/1",
            source="gupy",
        )
        job_dict = job.to_dict()
        self.assertEqual(job_dict["dedup_key"], "empresa x||java backend")

        live = LivenessResult(url="https://exemplo.com/1", alive=True, status_code=200)
        self.assertTrue(live.to_dict()["alive"])

        flt = FilterResult(passed=False, reasons=["Motivo"], job_id="1")
        self.assertEqual(flt.to_dict()["reasons"], ["Motivo"])

        ev = EvaluationResult(job_id="1", fit_score=80, tier="forte")
        self.assertEqual(ev.to_dict()["fit_score"], 80)

        crm = CrmEvent(
            event_id="e1",
            job_id="1",
            company="Empresa X",
            event_type="applied",
            timestamp="2026-12-15T10:00:00Z",
        )
        self.assertEqual(crm.to_dict()["event_type"], "applied")

        radar = RadarCandidate(company="Fintech Sul", source="hn_algolia", stack_evidence=["java"])
        self.assertEqual(radar.to_dict()["company"], "Fintech Sul")


if __name__ == "__main__":
    unittest.main()
