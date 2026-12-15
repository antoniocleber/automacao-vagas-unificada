"""Testes unitários para scripts/automacao_vagas/fact_check.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.automacao_vagas.config import load_config  # noqa: E402
from scripts.automacao_vagas.fact_check import verify_cv_facts  # noqa: E402


class TestFactCheck(unittest.TestCase):
    """Valida todas as 9 regras de honestidade factual em CVs e cartas."""

    def setUp(self) -> None:
        self.cfg = load_config(data_dir=tempfile.gettempdir())

    def test_clean_honest_cv_passes(self) -> None:
        clean_cv = (
            "Antonio Jesus, Desenvolvedor Backend Java.\n"
            "6 anos de experiência com Java, Spring Boot, RabbitMQ, SQL Server e Docker.\n"
            "Na MaxiFrota, atuou como referência técnica do time na recuperação de integrações críticas.\n"
            "Uso de GitHub Copilot Enterprise no fluxo diário de desenvolvimento.\n"
            "Familiaridade com MongoDB e Redis em projetos pontuais.\n"
            "Kubernetes utilizado no pipeline de subida de versão das APIs.\n"
            "Filas assíncronas no RabbitMQ (arquitetura orientada a eventos via mensageria).\n"
            "Plano de evolução: sem experiência em AWS, estudando fundamentos.\n"
            "Certificados Alura: 10 cursos concluídos (total de 86h).\n"
        )
        res = verify_cv_facts(clean_cv, config=self.cfg)
        self.assertTrue(res.passed, msg=res.to_dict())
        self.assertEqual(res.violations, [])
        self.assertEqual(res.warnings, [])

    def test_blocks_years_above_max(self) -> None:
        res = verify_cv_facts("Experiência de 8 anos com Java e Spring Boot.", config=self.cfg)
        self.assertFalse(res.passed)
        self.assertEqual(res.violations[0].rule, "max_tech_years")

    def test_blocks_positive_aws_but_allows_study_plan(self) -> None:
        bad = verify_cv_facts("Experiência prática em AWS EC2 e S3.", config=self.cfg)
        self.assertFalse(bad.passed)
        self.assertEqual(bad.violations[0].rule, "aws_zero_experience")

        good = verify_cv_facts("Pontos a desenvolver: sem experiência em AWS (plano de evolução).", config=self.cfg)
        self.assertTrue(good.passed, msg=good.to_dict())

    def test_blocks_em_dash_with_line_number(self) -> None:
        text = "Linha 1 ok.\nLinha 2 com travessão \u2014 proibido.\n"
        res = verify_cv_facts(text, config=self.cfg)
        self.assertFalse(res.passed)
        self.assertEqual(res.violations[0].rule, "no_em_dash")
        self.assertEqual(res.violations[0].line, 2)

    def test_blocks_formal_leadership_and_solo_architect(self) -> None:
        for phrase in ("Liderei equipe de 5 pessoas.", "Arquitetei sozinho o gateway."):
            res = verify_cv_facts(phrase, config=self.cfg)
            self.assertFalse(res.passed, msg=phrase)
            self.assertEqual(res.violations[0].rule, "no_formal_leadership")

    def test_blocks_disallowed_ai_in_maxifrota(self) -> None:
        text = "MaxiFrota (2022-2026)\nUso diário de Claude Code para acelerar entregas.\n"
        res = verify_cv_facts(text, config=self.cfg)
        self.assertFalse(res.passed)
        self.assertEqual(res.violations[0].rule, "maxifrota_ai_tool")

    def test_blocks_mongo_redis_proficiency_and_k8s_admin(self) -> None:
        mongo_res = verify_cv_facts("Proficiência avançada em MongoDB e Redis.", config=self.cfg)
        self.assertFalse(mongo_res.passed)
        self.assertEqual(mongo_res.violations[0].rule, "mongo_redis_familiarity_only")

        k8s_res = verify_cv_facts("Administração de cluster Kubernetes em produção.", config=self.cfg)
        self.assertFalse(k8s_res.passed)
        self.assertEqual(k8s_res.violations[0].rule, "kubernetes_no_cluster_admin")

    def test_blocks_unqualified_event_driven_and_warns_alura_84h(self) -> None:
        ev_res = verify_cv_facts("Experiência em arquitetura orientada a eventos.", config=self.cfg)
        self.assertFalse(ev_res.passed)
        self.assertEqual(ev_res.violations[0].rule, "event_driven_unqualified")

        alura_res = verify_cv_facts("10 cursos na Alura totalizando 84 horas.", config=self.cfg)
        self.assertTrue(alura_res.passed)
        self.assertEqual(len(alura_res.warnings), 1)
        self.assertEqual(alura_res.warnings[0].rule, "alura_hours_outdated")

    def test_year_variants_single_violation_and_nfd_normalization(self) -> None:
        for phrase in ("6+ anos em Java", "> 6 anos com Spring", "acima de 6 anos", "7-year Java"):
            res = verify_cv_facts(phrase, config=self.cfg)
            self.assertFalse(res.passed, msg=phrase)
            self.assertEqual(len([v for v in res.violations if v.rule == "max_tech_years"]), 1)

        combined = "Mais de 6 anos (8 anos) com Java e Spring."
        res_combined = verify_cv_facts(combined, config=self.cfg)
        self.assertEqual(len([v for v in res_combined.violations if v.rule == "max_tech_years"]), 1)

        nfd_text = "Desenvolvedor com proficie\u0302ncia em Redis."
        res_nfd = verify_cv_facts(nfd_text, config=self.cfg)
        self.assertFalse(res_nfd.passed)
        self.assertEqual(res_nfd.violations[0].rule, "mongo_redis_familiarity_only")

    def test_mongo_redis_proximity_aws_header_maxifrota_and_latex_dash(self) -> None:
        ok_title = verify_cv_facts(
            "Desenvolvedor Backend Senior: Java, familiaridade com MongoDB e Redis",
            config=self.cfg,
        )
        self.assertTrue(ok_title.passed, msg=ok_title.to_dict())

        bad_mongo = verify_cv_facts("MongoDB avancado", config=self.cfg)
        self.assertFalse(bad_mongo.passed)
        bad_redis = verify_cv_facts("proficiencia em Redis", config=self.cfg)
        self.assertFalse(bad_redis.passed)

        aws_header = verify_cv_facts("Pontos a desenvolver:\n- AWS (EC2 e S3)", config=self.cfg)
        self.assertTrue(aws_header.passed, msg=aws_header.to_dict())

        aws_neg = verify_cv_facts("Nao tenho experiencia em AWS (0 anos, estudo em andamento).", config=self.cfg)
        self.assertTrue(aws_neg.passed, msg=aws_neg.to_dict())

        for ai_tool in ("Claude", "ChatGPT", "Gemini"):
            bad_ai = verify_cv_facts(f"MaxiFrota\nUso de {ai_tool} no time.", config=self.cfg)
            self.assertFalse(bad_ai.passed, msg=ai_tool)
            self.assertEqual(bad_ai.violations[0].rule, "maxifrota_ai_tool")

        separate_section = verify_cv_facts(
            "MaxiFrota\nSistema de frotas.\n\nPROJETOS PESSOAIS\nUso de Claude Code e ChatGPT.",
            config=self.cfg,
        )
        self.assertTrue(separate_section.passed, msg=separate_section.to_dict())

        latex_dash = verify_cv_facts("Texto com --- travessao LaTeX.", config=self.cfg)
        self.assertFalse(latex_dash.passed)
        self.assertEqual(latex_dash.violations[0].rule, "no_em_dash")


if __name__ == "__main__":
    unittest.main()
