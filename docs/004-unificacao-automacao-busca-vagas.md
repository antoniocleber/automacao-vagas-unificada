---
title: "ADR-004: Unificação da Automação de Busca de Vagas"
type: decisao
status: estavel
created: 2026-12-15
updated: 2026-12-15
project: "2026-12-automacao-vagas-unificada"
sources: []
tags: [adr, decisao, automacao-vagas, busca-emprego]
---

# ADR-004: Unificação da Automação de Busca de Vagas

- **Data:** 2026-12-15
- **Status:** Aprovado

---

## Contexto

O fluxo de busca de vagas de [[antonio-jesus|Antonio Jesus]] estava dividido entre duas frentes paralelas:

1. O template local `ai-job-search-template` (no ambiente Windows), com `seen_jobs.json`, `job_search_tracker.csv`, `parse_glassdoor_alerts.py` e rotinas de avaliação/CV.
2. As skills e automações diárias no `workspace-multimidia` (`busca-vagas-diaria` às 08:13 e `alertas-glassdoor` às 10:01), gerando dois relatórios diários separados e exigindo sincronização manual de caminhos e estado entre Windows e Linux.

Além disso, a evolução de projetos open-source no GitHub (`career-ops`, `ai-job-search`, `JobSpy`, `job-board-aggregator`, `Resume-Matcher`, `JobFunnel`, `JobSync`, `JobTrack` e `gupy-jobs-scraper`) consolidou padrões maduros de coleta zero-token, verificação de liveness antes da avaliação, filtros determinísticos, persistência atômica com lock, validação anti-alucinação de CV (`verify-cv-facts`), checagem ATS determinística e CRM de candidaturas.

---

## Decisão

Unificar os dois fluxos em **um único projeto** ([[projetos/2026-12-automacao-vagas-unificada/README|Automação Unificada de Busca de Vagas]]) e **uma única automação** (`scripts/automacao_vagas/` + `scripts/automacao_vagas_cli.py` + skill unificada `automacao-vagas-diaria`), adotando os seguintes princípios:

1. **Separação estrita entre código e dados locais (`DATA_CONTRACT.md`):** código, skills e testes ficam versionados no Git; estado de execução (`seen_jobs.json`, `job_search_tracker.csv`, watchlist, radar, CRM, métricas e CVs) fica fora do Git em `data_dir` configurável via `--data-dir` ou `AUTOMACAO_VAGAS_DATA_DIR`.
2. **Portabilidade Linux/Windows sem caminhos hardcoded:** toda resolução de caminhos usa `pathlib.Path` e variáveis de ambiente em `scripts/automacao_vagas/config.py`.
3. **Arquitetura em 5 camadas:** Configuração, Descoberta Zero-Token (ATS públicos, Gupy, HN Algolia e Gmail Glassdoor `readonly`), Liveness + Filtros + Estado Atômico, Avaliação + Anti-Alucinação + ATS Check + CRM + Relatório Único (`relatorios/AAAA-MM-DD-automacao-vagas.md`) e CLI/Skill única.
4. **Governança e segurança preservadas:** nenhuma submissão externa automática sem aprovação explícita (`GEMINI.md` Regra 1), Gmail estritamente `readonly`, máximo de 6 anos por tecnologia, AWS = 0, tudo em PT-BR e zero travessões.

---

## Consequências & Próximos Passos

- **Positivas:** elimina duplicidade entre as rotinas 08:13 e 10:01, remove dependência de caminhos Windows fixos, reduz gasto de tokens com liveness/pré-filtro determinístico e centraliza métricas e CRM em um único pipeline testável.
- **Retrocompatibilidade:** `scripts/parse_glassdoor_alerts.py` será mantido como wrapper delegando ao pacote unificado, e o projeto predecessor [[projetos/2026-10-busca-emprego-java/README|Busca de Emprego Backend Java]] permanece preservado como histórico e referência.
- **Próximos marcos:** implementar conectores e estado atômico (M2), avaliação/anti-alucinação/ATS/CRM/relatório (M3), CLI e skill unificada (M4) e validação E2E (M5).

---

## Referências

- [[projetos/2026-12-automacao-vagas-unificada/README|Automação Unificada de Busca de Vagas]]
- [[projetos/2026-12-automacao-vagas-unificada/arquitetura|Arquitetura da Automação Unificada]]
- [[projetos/2026-12-automacao-vagas-unificada/DATA_CONTRACT|Contrato de Dados]]
- [[projetos/2026-10-busca-emprego-java/README|Busca de Emprego Backend Java]]
- [[002-migracao-claude-code-para-antigravity]]
