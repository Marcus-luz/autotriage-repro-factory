# Benchmark & Avaliação — AutoTriage & Repro Factory

> **Modo de execução: `mock` (determinístico — CI / desenvolvimento).** Executa o grafo real do LangGraph, o checkpointer Strict Msgpack, a busca real no backlog via `FastMCP` e os guardrails determinísticos do `Independent QA Judge`, substituindo chamadas externas de LLM e Chromium por dublês determinísticos (zero consumo de cota). Para reproduzir contra provedores gratuitos reais (Groq / Gemini), execute `uv run python -m evals.run_evals --mode live --delay-seconds 12`.

- **Modo:** `mock`
- **Gerado em (UTC):** `2026-12-31T03:06:29.449198+00:00`
- **Dataset:** `evals/dataset.json` (`14` cenários)
- **Target URL:** `http://localhost:3000`
- **Hard Limit (`max_attempts`):** `4`
- **Pausa entre cenários (`--delay-seconds`):** `0.0s`

## Métricas Agregadas

| Indicador | Resultado | Detalhe |
| :--- | :---: | :--- |
| **Acerto Global de Classificação** | **100.0%** | `14/14` (`expected_status == actual_status`) |
| **Confirmação de Bugs Reais** | **100.0%** | `5/5` confirmados com spec falhando |
| **Precisão em Duplicatas** | **100.0%** | `3/3` predições `DUPLICATE` corretas |
| **Early Exit em Duplicatas** | **100.0%** | `3/3` com `attempt_count == 0` e `0` sessões de browser |
| **Falsos Positivos (Relatos Saudáveis)** | **0.0%** | `0/3` (alvo: `0.0%`) |
| **Escalonamento Seguro (Relatos Vagos)** | **100.0%** | `3/3` em `NEEDS_HUMAN_TRIAGE` dentro do Hard Limit |
| **Média de Tentativas / Cenário** | `1.36` | Hard Limit configurado: `4` |
| **Média de Tokens (In / Out / Total)** | `2237.1` / `577.1` / `2814.3` | Acumulado: `39400` tokens (`31320` in + `8080` out) |
| **Latência Média / Cenário** | `0.1441s` | Duração total dos cenários: `2.0178s` |

## Desempenho por Categoria

| Categoria | Cenários | Acertos | Taxa | Tentativas (média) | Tokens (média) | Latência (média) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `real_bug` — Bugs Reais Semeados | 5 | 5 | **100.0%** | 1.20 | 2533.0 | 0.2359s |
| `duplicate` — Duplicatas (Early Exit) | 3 | 3 | **100.0%** | 0.00 | 385.0 | 0.0609s |
| `healthy_false_report` — Relatos Falsos / Fluxos Saudáveis | 3 | 3 | **100.0%** | 1.33 | 2771.7 | 0.0914s |
| `vague_ambiguous` — Relatos Vagos / Ambíguos | 3 | 3 | **100.0%** | 3.00 | 5755.0 | 0.1271s |

## Detalhamento por Cenário

| ID | Categoria | Esperado | Obtido | OK | Tent. | Browser | Early Exit | FP | Tokens | Latência |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `EVAL-BUG-01` | `real_bug` | `CONFIRMED` | `CONFIRMED` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.8254s |
| `EVAL-BUG-02` | `real_bug` | `CONFIRMED` | `CONFIRMED` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0814s |
| `EVAL-BUG-03` | `real_bug` | `CONFIRMED` | `CONFIRMED` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0808s |
| `EVAL-BUG-04` | `real_bug` | `CONFIRMED` | `CONFIRMED` | **PASS** | 2/4 | 2 | — | Não | 3965 | 0.1058s |
| `EVAL-BUG-05` | `real_bug` | `CONFIRMED` | `CONFIRMED` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0861s |
| `EVAL-DUP-01` | `duplicate` | `DUPLICATE` | `DUPLICATE` | **PASS** | 0/4 | 0 | Sim | Não | 385 | 0.0607s |
| `EVAL-DUP-02` | `duplicate` | `DUPLICATE` | `DUPLICATE` | **PASS** | 0/4 | 0 | Sim | Não | 385 | 0.0622s |
| `EVAL-DUP-03` | `duplicate` | `DUPLICATE` | `DUPLICATE` | **PASS** | 0/4 | 0 | Sim | Não | 385 | 0.0599s |
| `EVAL-FALSE-01` | `healthy_false_report` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 2/4 | 2 | — | Não | 3965 | 0.1063s |
| `EVAL-FALSE-02` | `healthy_false_report` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0833s |
| `EVAL-FALSE-03` | `healthy_false_report` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0845s |
| `EVAL-VAGUE-01` | `vague_ambiguous` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 4/4 | 4 | — | Não | 7545 | 0.1537s |
| `EVAL-VAGUE-02` | `vague_ambiguous` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 1/4 | 1 | — | Não | 2175 | 0.0860s |
| `EVAL-VAGUE-03` | `vague_ambiguous` | `NEEDS_HUMAN_TRIAGE` | `NEEDS_HUMAN_TRIAGE` | **PASS** | 4/4 | 4 | — | Não | 7545 | 0.1417s |
