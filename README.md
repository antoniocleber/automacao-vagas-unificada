---
title: "Automação Unificada de Busca de Vagas"
type: projeto
status: ativo
created: 2026-12-15
updated: 2026-12-15
project: "2026-12-automacao-vagas-unificada"
sources: []
tags: [projeto, automacao-vagas, busca-emprego, python, java]
---

# Automação Unificada de Busca de Vagas

> **Resumo:** Unificação dos fluxos anteriores de busca de vagas (`ai-job-search-template` e rotinas diárias `busca-vagas-diaria` e `alertas-glassdoor`) em um único projeto e uma única automação CLI + skill, incorporando boas práticas de projetos open-source do GitHub (`career-ops`, `ai-job-search`, `JobSpy`, `job-board-aggregator`, `Resume-Matcher`, `JobFunnel`, `JobSync`, `JobTrack`, `gupy-jobs-scraper`).

---

## 1. Visão Geral & Objetivo

- **Objetivo principal:** Consolidar descoberta zero-token, ingestão de alertas do Glassdoor (Gmail somente leitura), liveness check, filtros determinísticos, deduplicação atômica, avaliação de aderência com anti-alucinação, verificação ATS, CRM de candidaturas e geração de relatório diário único em um pacote Python multiplataforma (`scripts/automacao_vagas/`) e skill unificada.
- **Público / Cliente / Stakeholder:** [[antonio-jesus|Antonio Jesus]] (desenvolvedor backend Java/Spring).
- **Prazo-alvo:** Contínuo, com entregas incrementais por marcos M1 a M5.
- **Definição de Pronto (DoD):** Pipeline diário único executado via `scripts/automacao_vagas_cli.py`, coberto por testes automatizados, compatível com Linux e Windows sem caminhos hardcoded, respeitando rigorosamente as regras de privacidade, honestidade (máximo 6 anos por tecnologia, AWS = 0) e aprovação humana antes de qualquer candidatura externa.

---

## 2. Escopo & Entregáveis

- [x] **M1 (Governança, Projeto e Contrato de Dados):** Ficha do projeto, [[projetos/2026-12-automacao-vagas-unificada/arquitetura|Arquitetura]], [[projetos/2026-12-automacao-vagas-unificada/DATA_CONTRACT|Contrato de Dados]], [[wiki/decisoes/004-unificacao-automacao-busca-vagas|ADR-004]], `.gitignore` e `scripts/automacao_vagas/config.py` com testes.
- [x] **M2 (Motor de Coleta, Liveness e Estado Atômico):** Conectores Glassdoor Gmail, ATS públicos (Greenhouse, Lever, Ashby, Workable XML), Gupy Brasil, HN Algolia, verificação HTTP de liveness, filtros determinísticos e persistência atômica com lock.
- [x] **M3 (Avaliação, Fact-Check, ATS, CRM e Relatório):** Score determinístico 0-100%, validador `verify-cv-facts`, verificador ATS de PDF, CRM com timeline/upskill e relatório diário único + `daily.jsonl`.
- [x] **M4 (CLI Unificado, Skill Única e Integração):** `scripts/automacao_vagas_cli.py`, skill `.agents/skills/automacao-vagas-diaria/SKILL.md` e integração retrocompatível (`busca-vagas-diaria` e `alertas-glassdoor`) com suite `tests/automacao_vagas/test_cli.py`.
- [ ] **M5 (Validação E2E):** Cobertura completa de testes unitários, integração e cenários E2E.

---

## 3. Recursos & Referências na Wiki

- Projeto predecessor: [[projetos/2026-10-busca-emprego-java/README|Busca de Emprego Backend Java]]
- Decisão arquitetural: [[wiki/decisoes/004-unificacao-automacao-busca-vagas|ADR-004]]
- Arquitetura detalhada: [[projetos/2026-12-automacao-vagas-unificada/arquitetura|Arquitetura]]
- Contrato de dados: [[projetos/2026-12-automacao-vagas-unificada/DATA_CONTRACT|Contrato de Dados]]
- Entidades / Pessoas: [[antonio-jesus|Antonio Jesus]]
- Relatórios centralizados: [[relatorios/README|Relatórios Diários]]

---

## 4. Demandas Vinculadas

*(Consulte também [[demandas/PAINEL|Painel Central de Demandas]])*

- [ ] [[demandas/ativas/2026-12-15-unificacao-automacao-vagas|Unificação da Automação de Busca de Vagas (M1 a M5)]]

---

## 5. Registro de Marcos

- **2026-12-15:** Projeto inicializado e Milestone M1 (Governança, Projeto, Contrato de Dados e Configuração Multiplataforma) implementado.
- **2026-12-15:** Milestones M2 (Motor de Coleta, Liveness, Filtros e Estado Atômico) e M3 (Scoring, Fact-Check, ATS Check, CRM/Upskill e Relatório Único) concluídos (74 testes unitários).
- **2026-12-15:** Milestone M4 (F15a CLI unificado `scripts/automacao_vagas_cli.py`, F15b skill `automacao-vagas-diaria` + delegação das skills anteriores, F16 `tests/automacao_vagas/test_cli.py`) implementado.
