---
title: "Contrato de Dados: Automação Unificada de Busca de Vagas"
type: arquitetura
status: estavel
created: 2026-12-15
updated: 2026-12-15
project: "2026-12-automacao-vagas-unificada"
sources: []
tags: [contrato-dados, seguranca, privacidade, automacao-vagas]
---

# Contrato de Dados (`DATA_CONTRACT.md`)

Este documento define a fronteira estrita entre **código versionado no Git** e **dados pessoais/locais sensíveis** da automação unificada de busca de vagas, garantindo portabilidade entre Linux e Windows e conformidade com as regras de privacidade do `GEMINI.md`.

---

## 1. Separação Código vs. Dados Locais

### 1.1 Código Versionado (Git)
Fica armazenado e versionado em `workspace-multimidia`:
- Pacote Python: `scripts/automacao_vagas/` e CLI `scripts/automacao_vagas_cli.py`
- Wrapper retrocompatível: `scripts/parse_glassdoor_alerts.py`
- Skills e regras: `.agents/skills/automacao-vagas-diaria/` e `.agents/rules/busca-emprego.md`
- Documentação e ADRs: `projetos/2026-12-automacao-vagas-unificada/` e `wiki/decisoes/`
- Testes automatizados: `tests/automacao_vagas/`
- Relatórios diários sanitizados (sem PII/segredos): `relatorios/AAAA-MM-DD-automacao-vagas.md`

### 1.2 Dados Pessoais e de Execução (Fora do Git)
Ficam armazenados exclusivamente no diretório local de dados (`data_dir`), ignorados pelo `.gitignore`:
- `seen_jobs.json`: histórico de vagas já vistas e deduplicadas
- `job_search_tracker.csv`: planilha de acompanhamento de candidaturas
- `company_watchlist.json`: lista de empresas monitoradas em ATS
- `radar_candidates.json`: empresas candidatas descobertas pelo radar
- `crm_events.json`: eventos de timeline, contatos, entrevistas e notas
- `daily.jsonl`: métricas diárias em formato JSON Lines
- `documents/`: CVs gerados, cartas de apresentação e PDFs pessoais
- `.env`, `credentials*.json`, `token*.json`, `*.pem`, `*.key`: segredos e credenciais OAuth

---

## 2. Resolução Multiplataforma (Linux e Windows)

O pacote `scripts/automacao_vagas/config.py` resolve os caminhos usando `pathlib.Path`, `os.path.expandvars` e `Path.expanduser().resolve()`, sem nenhum caminho Windows hardcoded.

Ordem de precedência para `data_dir`:
1. Argumento explícito via CLI (`--data-dir <caminho>`) ou parâmetro `data_dir` em `load_config(data_dir=...)`
2. Variável de ambiente `AUTOMACAO_VAGAS_DATA_DIR`
3. Padrão multiplataforma: `Path.home() / ".automacao_vagas"`

Sobrescritas individuais opcionais por variável de ambiente:
- `AUTOMACAO_VAGAS_SEEN_PATH` (padrão: `<data_dir>/seen_jobs.json`)
- `AUTOMACAO_VAGAS_TRACKER_PATH` (padrão: `<data_dir>/job_search_tracker.csv`)
- `AUTOMACAO_VAGAS_WATCHLIST_PATH` (padrão: `<data_dir>/company_watchlist.json`)
- `AUTOMACAO_VAGAS_RADAR_PATH` (padrão: `<data_dir>/radar_candidates.json`)
- `AUTOMACAO_VAGAS_CRM_PATH` (padrão: `<data_dir>/crm_events.json`)
- `AUTOMACAO_VAGAS_DAILY_METRICS_PATH` (padrão: `<data_dir>/daily.jsonl`)
- `AUTOMACAO_VAGAS_REPORTS_DIR` (padrão: `<workspace_root>/relatorios`)
- `AUTOMACAO_VAGAS_BLOCKLIST` (lista separada por vírgula de empresas bloqueadas)

---

## 3. Esquemas dos Arquivos Principais

### 3.1 `seen_jobs.json`
Formato JSON UTF-8:

```json
{
  "seen": {
    "<key>": {
      "title": "Desenvolvedor Java Spring Boot",
      "company": "Empresa Exemplo",
      "url": "https://...",
      "first_seen": "2026-12-15",
      "fit": 82,
      "status": "novo",
      "glassdoor": 4.1,
      "reason": "Stack Java/Spring compativel",
      "source": "gupy"
    }
  }
}
```

Regras da chave `<key>`:
- `jobListingId` numérico (quando disponível, por exemplo Glassdoor)
- Caso contrário, `company||title` normalizado em lowercase e sem espaços extras

### 3.2 `job_search_tracker.csv`
CSV UTF-8 com cabeçalho obrigatório:

```csv
id,company,title,url,source,fit,status,applied_date,salary_info,notes
```

---

## 4. Regras Invioláveis

1. **Zero PII e segredos no Git:** nunca versionar CPF, RG, telefone pessoal, endereço residencial, tokens OAuth, chaves de API ou `.env`.
2. **Gmail somente leitura:** qualquer leitura de alertas do Glassdoor utiliza exclusivamente acesso `readonly`.
3. **Sem submissão automática:** nenhuma candidatura externa é enviada sem aprovação explícita do usuário (`GEMINI.md` Regra 1).
4. **Honestidade determinística:** máximo de 6 anos por tecnologia e AWS = 0.
