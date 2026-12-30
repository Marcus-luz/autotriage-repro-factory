# PDD — AutoTriage & Repro Factory

> **Versão:** 1.0 (Blueprint Oficial)  
> **Custo Alvo:** R$ 0,00 (100% Free Tiers + Open Source)  
> **Objetivo:** Transformar relatos vagos de bugs em tickets triados, com prova reproduzível (teste E2E `.spec` falhando, trace, vídeo e logs), sob governança rígida de custo e validação independente.

---

## 1. Problema e Escopo

Equipes de engenharia perdem horas triando relatos incompletos ou duplicados. O **AutoTriage & Repro Factory** automatiza a linha de produção de triagem e reprodução de bugs sem depender de visão computacional cara e sem permitir loops infinitos de tokens.

### Alinhamento com a Software Factory Agêntica
- **Passo 0 (Diretrizes):** Regras centralizadas em `AGENTS.md`.
- **Passo 1 (Triagem):** `Triage Agent` barra duplicatas antes de abrir navegador (*Early Exit*).
- **Passo 2 (Reprodução):** `Repro Agent` navega via *Accessibility Snapshots* do Playwright MCP.
- **Passo 4 (Quality Pipeline & Hard Limit):** Execução real em sandbox isolado (`e2e/.scratch/`) com trava determinística `attempt_count <= 4`.
- **Passo 5 (QA Independente):** `Independent QA Judge` valida evidências **sem** receber o histórico de raciocínio do `Repro Agent`.

---

## 2. Arquitetura Multiagente (LangGraph + MCP)

### 2.1 Fluxo de Execução
1. **Ingestão Assíncrona:** `POST /api/v1/reports` (FastAPI) persiste o ticket (`QUEUED`), retorna `202 Accepted` com `report_id` e dispara o grafo em background.
2. **Triagem (`Triage Agent`):** Consulta backlog via FastMCP. Se `is_duplicate == True`, encerra imediatamente (*Early Exit*, custo zero de browser).
3. **Loop Controlado (`Repro` → `Test Writer` → `QA Judge`):**
   - `Repro Agent` reproduz o erro na `target-app` via Playwright MCP.
   - `Test Writer Agent` gera arquivo `.spec` exclusivamente em `e2e/.scratch/` e executa no sandbox.
   - `Independent QA Judge` audita `raw_report` + código do `.spec` + saída/trace do runner.
4. **Roteamento Condicional & Hard Limit:**
   - `CONFIRMED` → Publica relatório final via FastMCP (`publish_triage_report`).
   - `RETRY` e `attempt_count < 4` → Volta para `Repro Agent` com `feedback_for_retry`.
   - `attempt_count >= 4` ou `ESCALATE` → Encerra como `needs-human-triage` com dossiê das tentativas.

### 2.2 Os 4 Agentes Especializados

| Agente | Papel | Ferramentas MCP | Saída Obrigatória |
| :--- | :--- | :--- | :--- |
| **1. Triage Agent** | Sanitiza relato, busca duplicatas, define severidade e rota alvo | `FastMCP`: `search_existing_issues` | `TriageResult` |
| **2. Repro Agent** | Navega na `target-app` via A11y snapshots e coleta erros de console/rede | `Playwright MCP` (`@playwright/mcp`) | `ReproAttempt` |
| **3. Test Writer Agent** | Converte passos em teste Playwright limpo em `e2e/.scratch/` e executa | `FastMCP`: `write_scratch_test`, `run_repro_test_in_sandbox` | `TestArtifact` |
| **4. Independent QA Judge** | Valida se o teste falhou **pelo bug reportado** (contexto isolado) | Leitura *read-only* de logs/trace/spec | `QAVerdict` |

---

## 3. Contratos de Estado (Pydantic v2 + LangGraph)

```python
from typing import Annotated, Literal, Optional, TypedDict
import operator
from pydantic import BaseModel

class TriageResult(BaseModel):
    is_duplicate: bool
    duplicate_of_id: Optional[str] = None
    severity: Literal["low", "medium", "high", "critical"]
    target_route: str
    hypothesis: str

class ReproAttempt(BaseModel):
    attempt_number: int
    reproduced: bool
    steps_executed: list[str]
    console_errors: list[str]
    network_errors: list[str]

class QAVerdict(BaseModel):
    decision: Literal["CONFIRMED", "RETRY", "ESCALATE"]
    reason: str
    feedback_for_retry: Optional[str] = None

class FactoryState(TypedDict):
    report_id: str
    raw_report: str
    triage: Optional[TriageResult]
    attempts: Annotated[list[ReproAttempt], operator.add]
    attempt_count: int  # Hard Limit: max 4
    generated_spec_path: Optional[str]
    test_exit_code: Optional[int]
    test_stdout: Optional[str]
    trace_path: Optional[str]
    qa_verdict: Optional[QAVerdict]
    final_status: str
```

---

## 4. Stack Tecnológica (100% Gratuita)

| Camada | Tecnologia | Observação |
| :--- | :--- | :--- |
| **LLMs** | Groq API (Llama 3.3 / Qwen) + Google AI Studio (Gemini Flash) | Free tiers com fallback automático em HTTP 429 |
| **Orquestração** | Python 3.11+, LangGraph, Pydantic v2, `langchain-mcp-adapters` | Checkpointer em SQLite (dev) ou PostgreSQL (prod) |
| **Servidores MCP** | `FastMCP` (Python) + `npx @playwright/mcp@latest` (Node 20+) | Navegação via *Accessibility Snapshots* (sem Vision LLM) |
| **E2E & Sandbox** | Playwright (Chromium headless) + Docker Compose | Grava `trace`, `video` e `screenshot` apenas em falha |
| **API** | FastAPI + Uvicorn (`BackgroundTasks`) | `POST /reports` retorna `202 Accepted` |
| **Persistência** | SQLite (local) / PostgreSQL (Supabase ou Neon free tier) | Tickets, estados do grafo e métricas |
| **Frontend** | React / Next.js + Tailwind CSS (ou HTML/JS leve) | Dashboard de disparo e acompanhamento |
| **Qualidade & CI** | Ruff, Pytest, GitHub Actions | Gratuito em repositórios públicos |

---

## 5. Aplicação Alvo (`target-app/`) — Os 5 Cenários Semeados

A aplicação alvo é um **Mini E-Commerce** autocontido com script de reset (`reset_seed.py`) e 5 cenários obrigatórios:

1. **Bug Lógico (Checkout):** Cupom `DESC10` pode ser aplicado repetidas vezes, deixando o total negativo sem erro. → Esperado: `CONFIRMED`.
2. **Bug Back-end (HTTP 500):** Busca com caracteres especiais (`%` ou `'`) retorna HTTP 500. → Esperado: `CONFIRMED`.
3. **Bug UI (Evento Quebrado):** Botão "Confirmar Endereço" no perfil não possui handler de clique. → Esperado: `CONFIRMED`.
4. **Ticket Duplicado:** Novo relato sobre "total negativo com cupom" quando a issue já existe no backlog. → Esperado: `DUPLICATE` (*Early Exit*).
5. **Relato Falso/Inválido:** Usuário diz que "o botão de Pix sumiu", mas o fluxo de Pix funciona normalmente. → Esperado: `needs-human-triage` (Hard Limit / `ESCALATE`, zero alucinação).

---

## 6. Estrutura Oficial de Diretórios

```text
autotriage-repro-factory/
├── AGENTS.md
├── README.md
├── docker-compose.yml
├── .env.example
├── pyproject.toml
├── docs/
│   └── PDD.md
├── .github/workflows/ci.yml
├── target-app/
│   ├── backend/
│   └── frontend/
├── mcp-servers/
│   └── triage_tools_mcp.py
├── orchestrator/
│   ├── state.py
│   ├── graph.py
│   ├── llm_factory.py
│   └── agents/
│       ├── triage.py
│       ├── repro.py
│       ├── test_writer.py
│       └── qa_judge.py
├── api/
│   └── main.py
├── e2e/
│   └── .scratch/
├── evals/
│   ├── scenarios.json
│   └── run_benchmark.py
└── dashboard/
```

---

## 7. Roadmap Incremental (Executar 1 Fase por Vez)

- **Fase 0:** Estrutura de pastas, `AGENTS.md`, `.env.example`, `pyproject.toml` (Ruff/Pytest) e backlog mockado com 2 issues.
- **Fase 1:** `target-app/` rodando localmente com os 5 cenários semeados + `reset_seed.py`.
- **Fase 2:** `Playwright MCP` + `FastMCP` (`search_existing_issues`, `write_scratch_test`, `run_repro_test_in_sandbox`, `publish_triage_report`) validados via MCP Inspector.
- **Fase 3:** `orchestrator/state.py`, `llm_factory.py`, `graph.py` e os 4 agentes com Hard Limit (`<= 4`) e QA Judge isolado.
- **Fase 4:** `playwright.config.ts` (`retain-on-failure`), `docker-compose.yml`, testes unitários Pytest e GitHub Actions.
- **Fase 5:** `api/main.py` (`202 Accepted`, status e artefatos) + `dashboard/`.
- **Fase 6:** `evals/scenarios.json` (10–15 casos), `run_benchmark.py` e `README.md` com métricas reais.