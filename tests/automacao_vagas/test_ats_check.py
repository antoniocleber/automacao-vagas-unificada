"""Testes unitários para scripts/automacao_vagas/ats_check.py."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.ats_check import (  # noqa: E402
    check_ats_readability,
    extract_text_from_pdf,
)


class TestAtsCheck(unittest.TestCase):
    """Valida checagem de legibilidade ATS, encoding, seções e extração de PDF."""

    def test_valid_cv_text_passes_with_keyword_coverage(self) -> None:
        cv_text = (
            "Antonio Cleber Queiroz de Jesus\n"
            "E-mail: antonio@exemplo.com | Telefone: (71) 99999-0000\n\n"
            "RESUMO\n"
            "Desenvolvedor Backend Java com 6 anos de experiência em Spring Boot.\n\n"
            "EXPERIÊNCIA\n"
            "MaxiFrota: desenvolvimento de microsserviços em Java 17, RabbitMQ, PostgreSQL e Docker.\n\n"
            "FORMAÇÃO\n"
            "Bacharelado em Sistemas de Informação.\n\n"
            "HABILIDADES\n"
            "Java, Spring Boot, JPA, Hibernate, JUnit, Mockito, GitLab CI.\n"
        )
        res = check_ats_readability(
            cv_text,
            job_keywords=["Java", "Spring Boot", "RabbitMQ", "Kafka"],
        )
        self.assertTrue(res.passed, msg=res.errors)
        self.assertTrue(res.has_contact_info)
        self.assertEqual(
            set(res.sections_found),
            {"resumo", "experiencia", "formacao", "habilidades"},
        )
        self.assertEqual(res.missing_sections, [])
        self.assertEqual(res.matched_keywords, ["Java", "Spring Boot", "RabbitMQ"])
        self.assertEqual(res.missing_keywords, ["Kafka"])
        self.assertEqual(res.keyword_coverage, 0.75)

    def test_short_text_encoding_issue_and_multicolumn_risk(self) -> None:
        bad_short = check_ats_readability("Texto curto\ufffd")
        self.assertFalse(bad_short.passed)
        self.assertTrue(len(bad_short.encoding_issues) >= 1)
        self.assertTrue(any("curto" in err.lower() for err in bad_short.errors))

        multicolumn = (
            "RESUMO                                  CONTATO\n"
            "Java Backend                            antonio@exemplo.com\n"
            "EXPERIÊNCIA                             HABILIDADES\n"
            "MaxiFrota                               Spring Boot, Docker, SQL\n"
            "FORMAÇÃO                                IDIOMAS\n"
            "Sistemas de Informação                  Português nativo\n"
        )
        multi_res = check_ats_readability(multicolumn)
        self.assertTrue(multi_res.multicolumn_risk)
        self.assertTrue(any("múltiplas colunas" in w.lower() for w in multi_res.warnings))

    def test_pdf_extraction_with_pdftotext_and_page_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf_file = Path(tmp) / "cv.pdf"
            pdf_file.write_bytes(b"%PDF-1.4 dummy")

            fake_stdout = (
                "Antonio Jesus - antonio@exemplo.com\n"
                "RESUMO\nJava e Spring Boot com 6 anos de experiência em sistemas distribuídos.\n"
                "EXPERIÊNCIA\nMaxiFrota backend.\n"
                "\f"
                "FORMAÇÃO\nSistemas de Informação.\n"
                "HABILIDADES\nJava, Spring Boot, Docker, PostgreSQL.\n"
            )
            fake_proc = subprocess.CompletedProcess(
                args=["pdftotext"],
                returncode=0,
                stdout=fake_stdout,
                stderr="",
            )
            with patch("scripts.automacao_vagas.ats_check.shutil.which", return_value="/usr/bin/pdftotext"):
                with patch("scripts.automacao_vagas.ats_check.subprocess.run", return_value=fake_proc):
                    text, pages, extractor = extract_text_from_pdf(pdf_file)
                    self.assertEqual(extractor, "pdftotext")
                    self.assertEqual(pages, 2)
                    self.assertIn("MaxiFrota", text)

                    ok_res = check_ats_readability(pdf_file, expected_pages=2)
                    self.assertTrue(ok_res.passed, msg=ok_res.errors)
                    self.assertEqual(ok_res.page_count, 2)

                    mismatch_res = check_ats_readability(pdf_file, expected_pages=1)
                    self.assertFalse(mismatch_res.passed)
                    self.assertTrue(any("páginas" in e.lower() for e in mismatch_res.errors))

    def test_missing_pdf_returns_graceful_error(self) -> None:
        res = check_ats_readability(Path("/tmp/nao_existe_cv_12345.pdf"), is_pdf=True)
        self.assertFalse(res.passed)
        self.assertTrue(res.extractor.startswith("error:"))

    def test_year_ranges_control_chars_txt_path_and_right_aligned_dates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            txt_file = Path(tmp) / "cv_datas.txt"
            txt_file.write_text(
                "Antonio Jesus\n"
                "RESUMO\nDesenvolvedor Backend Java com 6 anos de experiencia.\n"
                "EXPERIENCIA\n"
                "MaxiFrota                                2022 - 2026\n"
                "Empresa Anterior                         Jan 2020 - 2022\n"
                "FORMACAO\n"
                "Sistemas de Informacao                   2018 - 2022\n"
                "HABILIDADES\n"
                "Java, Spring Boot, RabbitMQ, Docker.\n",
                encoding="utf-8",
            )
            res = check_ats_readability(str(txt_file))
            self.assertEqual(res.extractor, "txt_file")
            self.assertFalse(res.has_contact_info)
            self.assertFalse(res.multicolumn_risk)

        ctrl_res = check_ats_readability(
            "antonio@exemplo.com\nRESUMO\nJava Spring Boot com texto suficiente para cem caracteres.\x85\x7f"
        )
        self.assertFalse(ctrl_res.passed)
        self.assertTrue(len(ctrl_res.encoding_issues) >= 1)

        with tempfile.TemporaryDirectory() as tmp:
            pdf_file = Path(tmp) / "trailing_ff.pdf"
            pdf_file.write_bytes(b"%PDF-1.4 dummy")
            fake_proc = subprocess.CompletedProcess(
                args=["pdftotext"],
                returncode=0,
                stdout="Pagina 1\fPagina 2\f",
                stderr="",
            )
            with patch("scripts.automacao_vagas.ats_check.shutil.which", return_value="/usr/bin/pdftotext"):
                with patch("scripts.automacao_vagas.ats_check.subprocess.run", return_value=fake_proc):
                    _, pages, _ = extract_text_from_pdf(pdf_file)
                    self.assertEqual(pages, 2)


if __name__ == "__main__":
    unittest.main()
