"""Testes unitários para provedores e compatibilidade retroativa."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import parse_glassdoor_alerts  # noqa: E402
from scripts.automacao_vagas.providers import (  # noqa: E402
    AshbyProvider,
    GlassdoorGmailProvider,
    GreenhouseProvider,
    GupyProvider,
    HnAlgoliaProvider,
    LeverProvider,
    PlatformRateLimiter,
    WorkableXmlProvider,
    scan_ats_watchlist,
)

FIXTURES_DIR = ROOT_DIR / "tests" / "e2e_automacao_vagas" / "fixtures"


class TestPlatformRateLimiter(unittest.TestCase):
    """Valida o limitador de taxa determinístico por plataforma."""

    def test_rate_limiter_enforces_interval_with_fake_clock(self) -> None:
        now = [100.0]
        sleeps: list[float] = []

        def fake_clock() -> float:
            return now[0]

        def fake_sleeper(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        limiter = PlatformRateLimiter(
            min_interval_seconds=2.0,
            per_platform_intervals={"gupy": 0.5},
            clock=fake_clock,
            sleeper=fake_sleeper,
        )

        self.assertEqual(limiter.wait("greenhouse"), 0.0)
        now[0] += 0.5
        waited = limiter.wait("greenhouse")
        self.assertAlmostEqual(waited, 1.5)
        self.assertEqual(sleeps, [1.5])

        # Plataforma independente não sofre espera da outra
        self.assertEqual(limiter.wait("gupy"), 0.0)
        now[0] += 0.1
        self.assertAlmostEqual(limiter.wait("gupy"), 0.4)


class TestGlassdoorGmailAndBackCompat(unittest.TestCase):
    """Valida GlassdoorGmailProvider e compatibilidade do CLI parse_glassdoor_alerts.py."""

    def test_parse_sample_html_and_dedup(self) -> None:
        raw_html = (FIXTURES_DIR / "glassdoor_alerts_sample.html").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            seen_path = tmp_path / "seen_jobs.json"
            tracker_path = tmp_path / "job_search_tracker.csv"

            seen_path.write_text(
                json.dumps(
                    {
                        "seen": {
                            "9001003": {
                                "company": "JaVisto Tecnologia",
                                "title": "Desenvolvedor Java Pleno",
                                "url": "https://www.glassdoor.com.br/job-listing/j?jl=9001003",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            tracker_path.write_text(
                "company,title\nBetaPay,Engenheiro de Software\n",
                encoding="utf-8",
            )

            provider = GlassdoorGmailProvider()
            postings = provider.fetch_jobs(
                raw_html=raw_html,
                seen_path=seen_path,
                tracker_path=tracker_path,
            )
            self.assertEqual(len(postings), 1)
            self.assertEqual(postings[0].id, "9001001")
            self.assertEqual(postings[0].company, "Acme Brasil")
            self.assertEqual(postings[0].glassdoor_rating, 4.2)
            self.assertEqual(postings[0].age_days, 3)

    def test_legacy_cli_backwards_compatibility(self) -> None:
        sample_path = FIXTURES_DIR / "glassdoor_alerts_sample.html"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            seen_path = tmp_path / "seen.json"
            tracker_path = tmp_path / "tracker.csv"
            buf = io.StringIO()
            argv = [
                "parse_glassdoor_alerts.py",
                "-i",
                str(sample_path),
                "--seen",
                str(seen_path),
                "--tracker",
                str(tracker_path),
                "--compact",
            ]
            with mock.patch.object(sys, "argv", argv), redirect_stdout(buf):
                code = parse_glassdoor_alerts.main()
            self.assertEqual(code, 0)
            output = buf.getvalue()
            self.assertIn("EMAILS=1 UNIQUE=3", output)
            self.assertIn("9001001 | Acme Brasil", output)

    def test_legacy_script_has_no_windows_hardcoded_path(self) -> None:
        content = (ROOT_DIR / "scripts" / "parse_glassdoor_alerts.py").read_text(encoding="utf-8")
        self.assertNotIn("C:\\Users", content)


class TestPublicAtsGupyAndHnProviders(unittest.TestCase):
    """Valida provedores ATS públicos, Gupy e HN Algolia com fixtures reais."""

    def test_greenhouse_lever_ashby_workable_and_watchlist(self) -> None:
        gh_body = (FIXTURES_DIR / "ats_greenhouse.json").read_text(encoding="utf-8")
        lv_body = (FIXTURES_DIR / "ats_lever.json").read_text(encoding="utf-8")
        as_body = (FIXTURES_DIR / "ats_ashby.json").read_text(encoding="utf-8")
        wk_body = (FIXTURES_DIR / "ats_workable.xml").read_text(encoding="utf-8")

        def fake_fetcher(url: str, _h: dict[str, str] | None, _t: float) -> tuple[int, str]:
            if "greenhouse" in url:
                return 200, gh_body
            if "lever" in url:
                return 200, lv_body
            if "ashby" in url:
                return 200, as_body
            if "workable" in url:
                return 200, wk_body
            return 404, ""

        limiter = PlatformRateLimiter(min_interval_seconds=0.0)
        gh_jobs = GreenhouseProvider("acme", fetcher=fake_fetcher, rate_limiter=limiter).fetch_jobs()
        self.assertEqual(len(gh_jobs), 4)
        self.assertEqual(gh_jobs[0].source, "greenhouse")

        lv_jobs = LeverProvider("beta", fetcher=fake_fetcher, rate_limiter=limiter).fetch_jobs()
        self.assertEqual(len(lv_jobs), 2)
        self.assertEqual(lv_jobs[0].employment_type, "CLT")

        as_jobs = AshbyProvider("gamma", fetcher=fake_fetcher, rate_limiter=limiter).fetch_jobs()
        self.assertEqual(len(as_jobs), 2)
        self.assertEqual(as_jobs[0].id, "ashby-3001")

        wk_jobs = WorkableXmlProvider("delta", fetcher=fake_fetcher, rate_limiter=limiter).fetch_jobs()
        self.assertEqual(len(wk_jobs), 1)
        self.assertEqual(wk_jobs[0].remote_type, "remote")

        watchlist = [
            {"company": "Acme", "ats": "greenhouse", "slug": "acme"},
            {"company": "Beta", "ats": "lever", "slug": "beta"},
            {"company": "Gamma", "ats": "ashby", "slug": "gamma"},
            {"company": "Delta", "ats": "workable", "slug": "delta"},
        ]
        all_jobs = scan_ats_watchlist(watchlist, rate_limiter=limiter, fetcher=fake_fetcher)
        self.assertEqual(len(all_jobs), 9)

    def test_gupy_provider(self) -> None:
        gupy_body = (FIXTURES_DIR / "gupy_jobs.json").read_text(encoding="utf-8")
        provider = GupyProvider(fetcher=lambda _u, _h, _t: (200, gupy_body))
        jobs = provider.fetch_jobs(query="Java")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].company, "Pagamentos Bahia")
        self.assertEqual(jobs[0].remote_type, "remote")
        self.assertEqual(jobs[0].employment_type, "CLT")
        self.assertIn("Salvador", jobs[0].location)

    def test_hn_algolia_provider_jobs_and_radar(self) -> None:
        hn_body = (FIXTURES_DIR / "hn_algolia.json").read_text(encoding="utf-8")
        provider = HnAlgoliaProvider(fetcher=lambda _u, _h, _t: (200, hn_body))
        jobs = provider.fetch_jobs(query="Java")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].company, "Fintech Sul")
        self.assertEqual(jobs[0].remote_type, "remote")

        candidates = provider.fetch_radar_candidates(query="Java")
        self.assertEqual(len(candidates), 2)
        self.assertIn("java", candidates[0].stack_evidence)
        self.assertIn("spring boot", candidates[0].stack_evidence)

    def test_glassdoor_downlevel_mso_single_quotes_decimal_salary_and_corrupt_seen(self) -> None:
        html_raw = (
            "<!--[if mso]><div>Ignorar</div><![endif]-->"
            "<!--[if !mso]><!-->"
            "<a href='https://www.glassdoor.com.br/job-listing/j?jl=888777&utm=age2d'>"
            "<div>Fintech Recife</div><div>4,5</div><div>Java Senior</div>"
            "<div>Brasil (Remoto)</div><div>R$ 8.5k - 10.5k</div>"
            "</a>"
            "<!--<![endif]-->"
        )
        with tempfile.TemporaryDirectory() as tmp:
            seen_path = Path(tmp) / "seen.json"
            seen_path.write_text("{corrompido", encoding="utf-8")
            postings = GlassdoorGmailProvider().fetch_jobs(
                raw_html=html_raw,
                seen_path=seen_path,
            )
            self.assertEqual(len(postings), 1)
            self.assertEqual(postings[0].id, "888777")
            self.assertEqual(postings[0].salary_min, 8500)
            self.assertEqual(postings[0].salary_max, 10500)

    def test_null_json_fields_and_workable_xml_namespace(self) -> None:
        gh_null = json.dumps({"jobs": None})
        self.assertEqual(
            GreenhouseProvider("x", fetcher=lambda _u, _h, _t: (200, gh_null)).fetch_jobs(),
            [],
        )

        lv_overflow = json.dumps(
            [{"id": "1", "text": "Java Dev", "hostedUrl": "https://x/1", "createdAt": 999999999999999999}]
        )
        lv_jobs = LeverProvider("x", fetcher=lambda _u, _h, _t: (200, lv_overflow)).fetch_jobs()
        self.assertEqual(len(lv_jobs), 1)
        self.assertEqual(lv_jobs[0].published_at, "")

        ns_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workable xmlns="https://workable.com/ns">'
            "<jobs><job><id>w1</id><title>Java Pleno</title>"
            "<url>https://x/w1</url><location>Brasil</location>"
            "<workplace_type>remote</workplace_type></job></jobs></workable>"
        )
        wk_jobs = WorkableXmlProvider("x", fetcher=lambda _u, _h, _t: (200, ns_xml)).fetch_jobs()
        self.assertEqual(len(wk_jobs), 1)
        self.assertEqual(wk_jobs[0].title, "Java Pleno")


if __name__ == "__main__":
    unittest.main()
