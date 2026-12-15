"""Testes unitários para scripts/automacao_vagas/liveness.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.liveness import check_liveness  # noqa: E402


class TestLiveness(unittest.TestCase):
    """Valida checagem de disponibilidade HTTP sem uso de rede real."""

    def test_empty_and_invalid_urls(self) -> None:
        for bad in ("", "   ", "ftp://exemplo.com/vaga", "sem-esquema.com"):
            res = check_liveness(bad)
            self.assertFalse(res.alive)
            self.assertIsNone(res.status_code)
            self.assertIn("URL", res.reason)

    def test_404_and_410_are_dead(self) -> None:
        for code in (404, 410):
            res = check_liveness(
                f"https://exemplo.com/vaga/{code}",
                fetcher=lambda _u, _h, _t, c=code: (c, "Not Found"),
            )
            self.assertFalse(res.alive)
            self.assertEqual(res.status_code, code)
            self.assertFalse(res.unverified)

    def test_403_and_429_are_alive_but_unverified(self) -> None:
        for code in (403, 429):
            res = check_liveness(
                f"https://exemplo.com/vaga/{code}",
                fetcher=lambda _u, _h, _t, c=code: (c, "Blocked"),
            )
            self.assertTrue(res.alive)
            self.assertEqual(res.status_code, code)
            self.assertTrue(res.unverified)

    def test_200_closed_text_heuristics_ptbr_and_en(self) -> None:
        closed_bodies = (
            "<html><body>Esta vaga n&atilde;o est&aacute; mais dispon&iacute;vel.</body></html>",
            "<html><body>Processo seletivo encerrado para esta posição.</body></html>",
            "<html><body>Sorry, this job has expired.</body></html>",
            "<html><body>The position has been filled.</body></html>",
        )
        for body in closed_bodies:
            res = check_liveness(
                "https://exemplo.com/vaga/ok",
                fetcher=lambda _u, _h, _t, b=body: (200, b),
            )
            self.assertFalse(res.alive, msg=f"Deveria detectar encerramento em: {body}")
            self.assertEqual(res.status_code, 200)

    def test_200_active_job(self) -> None:
        res = check_liveness(
            "https://exemplo.com/vaga/ativa",
            fetcher=lambda _u, _h, _t: (200, "<h1>Desenvolvedor Java Senior</h1>"),
        )
        self.assertTrue(res.alive)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.unverified)

    def test_network_exception_returns_alive_unverified(self) -> None:
        def failing_fetcher(_u: str, _h: dict[str, str] | None, _t: float) -> tuple[int, str]:
            raise TimeoutError("Tempo esgotado")

        res = check_liveness("https://exemplo.com/vaga/timeout", fetcher=failing_fetcher)
        self.assertTrue(res.alive)
        self.assertTrue(res.unverified)
        self.assertIsNone(res.status_code)


if __name__ == "__main__":
    unittest.main()
