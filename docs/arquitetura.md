---
title: "Arquitetura: Automação Unificada de Busca de Vagas"
type: arquitetura
status: ativo
created: 2026-12-15
updated: 2026-12-15
project: "2026-12-automacao-vagas-unificada"
sources: []
tags: [arquitetura, automacao-vagas, python, mermaid]
---

# Arquitetura: Automação Unificada de Busca de Vagas

Este documento detalha a arquitetura em 5 camadas da automação unificada de busca de vagas, consolidando o fluxo de `busca-vagas-diaria` (08:13), `alertas-glassdoor` (10:01) e `ai-job-search-template`, além de padrões selecionados de projetos open-source do GitHub.

---

## 1. Visão em 5 Camadas

1. **Camada 1 - Configuração e Contrato de Dados (`DATA_CONTRACT.md` + `automacao_vagas/config.py`):**
   - Separa código versionado (scripts, skills, documentação, testes) de dados locais/sensíveis (`seen_jobs.json`, `job_search_tracker.csv`, watchlist, radar, CRM, documentos pessoais).
   - Resolução multiplataforma (Linux/Windows) via `pathlib.Path`, variável de ambiente `AUTOMACAO_VAGAS_DATA_DIR` e argumento `--data-dir`, sem nenhum caminho Windows hardcoded.
2. **Camada 2 - Descoberta Zero-Token (`automacao_vagas/providers/`):**
   - Conectores modulares com interface `Provider` e rate-limiter por plataforma (padrão `job-board-aggregator` e `JobSpy`).
   - Fontes: ATS públicos (Greenhouse, Lever, Ashby, Workable XML), API pública da Gupy Brasil (`gupy-jobs-scraper`), HN Who is Hiring via Algolia API, e ingestão HTML de alertas do Glassdoor no Gmail em modo estritamente `readonly` (`parse_glassdoor_alerts.py` refatorado).
3. **Camada 3 - Liveness, Pré-Filtro e Estado Atômico (`liveness.py`, `filters.py`, `state.py`):**
   - Verificação HTTP zero-token (`check-liveness`, padrão `career-ops`) antes de gastar tokens de avaliação.
   - Filtros determinísticos: `company_block_list` (padrão `JobFunnel`), idade máxima da vaga (`max_listing_days = 14`), regime CLT, geografia Brasil/Salvador/remoto, stack Java/Spring Boot e nota Glassdoor >= 3.0.
   - Persistência atômica com lock de arquivo em `seen_jobs.json`, `job_search_tracker.csv`, `company_watchlist.json`, `radar_candidates.json` e comando `recover` para validação/reconstrução de integridade.
4. **Camada 4 - Avaliação, Anti-Alucinação, ATS, CRM e Relatório (`scoring.py`, `fact_check.py`, `ats_check.py`, `crm.py`, `reporting.py`):**
   - Score determinístico 0-100% com gate de 75% (padrão `career-ops`): >= 75% forte, 65-74% borderline, < 65% descarte.
   - Validador `verify-cv-facts`: bloqueia > 6 anos por tecnologia, AWS > 0, travessões e afirmações fora do perfil base (`career-ops` + `Resume-Matcher`).
   - Verificador determinístico de legibilidade ATS para PDF/texto (`pdftotext`/`pypdf`, padrão `Resume-Matcher` + `ai-job-search`).
   - CRM (`JobSync`, `JobTrack`, `ai-job-search`): timeline de estágios, contatos, entrevistas, banco de perguntas e plano `upskill`.
   - Relatório diário único em PT-BR sem travessão (`relatorios/AAAA-MM-DD-automacao-vagas.md`) + métricas em `daily.jsonl`.
5. **Camada 5 - Orquestração CLI + Skill Única (`scripts/automacao_vagas_cli.py` + `.agents/skills/automacao-vagas-diaria/SKILL.md`):**
   - Ponto de entrada CLI único (`run-daily`, `scan`, `parse-gmail`, `evaluate`, `verify-cv`, `ats-check`, `crm`, `recover`).
   - Skill unificada com gate humano obrigatório antes de qualquer submissão externa (`GEMINI.md` Regra 1).

---

## 2. Diagrama de Fluxo

```mermaid
flowchart TD
    CFG["Camada 1: Config e DATA_CONTRACT (config.py)"] --> PROV["Camada 2: Descoberta Zero-Token (ATS, Gupy, HN, Glassdoor Gmail)"]
    PROV --> LIVE["Camada 3a: Liveness HTTP Zero-Token (liveness.py)"]
    LIVE --> FILT["Camada 3b: Filtros Deterministicos e Blocklist (filters.py)"]
    FILT --> STATE["Camada 3c: Deduplicacao e Estado Atomico com Lock (state.py)"]
    STATE --> SCORE["Camada 4a: Score 0-100% e Gate 75% (scoring.py)"]
    SCORE --> FACT["Camada 4b: Anti-Alucinacao e ATS Check (fact_check.py, ats_check.py)"]
    FACT --> CRM["Camada 4c: CRM, Upskill e Relatorio Unico (crm.py, reporting.py)"]
    CRM --> CLI["Camada 5: CLI Unificado + Skill com Gate Humano"]
```

---

## 3. Padrões Open-Source Incorporados

| Projeto de Referência | Padrão Adotado |
| :--- | :--- |
| `career-ops` | Verificação de liveness antes de avaliar, score determinístico com gate, `verify-cv-facts` anti-alucinação |
| `ai-job-search` | Fluxo integrado de avaliação, CRM de candidaturas e análise de lacunas (`upskill`) |
| `JobSpy` / `job-board-aggregator` | Interface modular de provedores com rate-limit por plataforma e execução concorrente controlada |
| `gupy-jobs-scraper` | Consulta estruturada na API pública da Gupy (`workplaceType`, `city`, `state`) |
| `Resume-Matcher` | Verificação determinística de legibilidade ATS e aderência de palavras-chave |
| `JobFunnel` | Lista de bloqueio de empresas (`company_block_list`), filtros de idade e persistência estruturada |
| `JobSync` / `JobTrack` | Timeline de estágios, contatos, entrevistas e histórico de eventos em CRM |
