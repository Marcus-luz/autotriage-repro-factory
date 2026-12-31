<div align="center">
  <img src="docs/assets/autotriage-logo.svg" alt="AutoTriage Repro Factory Logo" width="84" height="84" />
  <h1>AutoTriage &amp; Repro Factory</h1>
  <p><strong>Plataforma SaaS multiagente de triagem e reprodução determinística de bugs E2E: sem alucinações, sem Vision LLM caro e 100% em Free Tier.</strong></p>

  <p>
    <a href="https://github.com/Marcus-luz/autotriage-repro-factory/actions/workflows/ci.yml"><img src="https://github.com/Marcus-luz/autotriage-repro-factory/actions/workflows/ci.yml/badge.svg" alt="CI: Quality, Unit &amp; E2E Sandbox" /></a>
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12" />
    <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&amp;logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/React-19%20%2B%20Vite-61DAFB?logo=react&amp;logoColor=black" alt="React 19" />
    <img src="https://img.shields.io/badge/LangGraph-StateGraph-1C3C3C" alt="LangGraph" />
    <img src="https://img.shields.io/badge/FastMCP-MCP%20Tools-0D9488" alt="FastMCP" />
    <img src="https://img.shields.io/badge/Playwright-Chromium%20Sandbox-2EAD33?logo=playwright&amp;logoColor=white" alt="Playwright" />
    <img src="https://img.shields.io/badge/Docker-Multi--Stage%20Sandbox-2496ED?logo=docker&amp;logoColor=white" alt="Docker" />
    <img src="https://img.shields.io/badge/Custo%20Alvo-100%25%20Free%20Tier%20(US%24%200.00)-10B981" alt="Cost" />
  </p>
</div>

---

## O Problema Real Resolvido

Equipes de engenharia desperdiçam horas semanais triando relatos incompletos, vagos ou duplicados ("não funciona", "o botão sumiu"). Por outro lado, pipelines ingênuos com agentes autônomos costumam sofrer de três falhas críticas:

1. **Custo descontrolado:** enviar screenshots em base64 a cada clique para modelos multimodais caros ou entrar em loops infinitos de tentativas.
2. **Falsos positivos (alucinação):** o mesmo agente que explorou a tela se convence de que encontrou um bug sem prova executável.
3. **Insegurança operacional:** código gerado por IA rodando sem limites, sobrescrevendo testes principais ou vazando arquivos fora do sandbox.

O **AutoTriage & Repro Factory** resolve esse fluxo ponta a ponta transformando relatos brutos em **dossiês verificados com evidência reproduzível**: teste automatizado `pytest-playwright` falhando em `e2e/.scratch/`, `trace.zip`, vídeo `.webm`, screenshot da falha e relatório estruturado em JSON/Markdown. Quando um relato é duplicado ou não reproduzível, a fábrica encerra cedo como `DUPLICATE` ou escala com segurança para `NEEDS_HUMAN_TRIAGE` sob travas determinísticas.

---

## Experiência SaaS: Landing Page, Application Plane e Control Plane

A aplicação entrega uma SPA React 19 + TypeScript + Tailwind v4 compilada em `frontend/dist/` e servida diretamente pelo FastAPI em `http://127.0.0.1:8000` (com fallback seguro para rotas de cliente e isolamento estrito de `/api/*`):

- **Landing Page (`/`):** proposta de valor, demonstração interativa de evidências, prova empírica carregada ao vivo de `/api/v1/evals/latest`, visão arquitetural e tiers SaaS demonstráveis.
- **Application Plane (`/app`, `/app/new`, `/app/runs/:id`):** alternador de workspaces multi-tenant (`Acme E-commerce`, `PampaPay Fintech`, `Demo QA Lab`) com isolamento por header `X-Tenant-ID`, disparo com 5 cenários canônicos do PDD, stepper horizontal em tempo real e sala de investigação com syntax highlighting Python, evidências visuais carregadas via Blob autenticado, relatório Markdown e trilha cronológica.
- **Control Plane (`/app/evals`, `/app/governance`):** painel interativo de benchmarks com gráficos Recharts e matriz filtrável dos 14 cenários, atribuição de uso e custos por tenant (`$0.00` em Free Tier + estimativa transparente de referência em tier pago), políticas ativas de segurança, matriz de prontidão Enterprise e trilha de auditoria global com navegação direta para o tenant de cada execução.

### Landing Page SaaS (`/`)

![Landing Page SaaS: AutoTriage & Repro Factory](docs/assets/landing-preview.png)

### Sala de Investigação e Evidências (`/app/runs/:id`)

![Sala de Investigação com Evidências: AutoTriage & Repro Factory](docs/assets/dashboard-preview.png)

*Capturas geradas de forma reprodutível via Playwright ([`scripts/capture_dashboard_preview.py`](scripts/capture_dashboard_preview.py)) sobre a SPA React servida pela própria API FastAPI em `http://127.0.0.1:8000`.*

---

## Arquitetura do Sistema

```mermaid
flowchart LR
    SPA["SPA React 19 em frontend/dist/ (Landing, App Plane, Control Plane)"] -->|"REST v1 + X-Tenant-ID (202 Accepted)"| API["FastAPI Multi-Tenant + ReportStore (Semaphore 1)"]
    API -->|"astream + thread_id"| LG["LangGraph StateGraph (AsyncSqliteSaver Strict Msgpack)"]

    subgraph Agents["Pipeline Multiagente (Groq <-> Gemini Flash Free Tier)"]
        T["1. Triage Agent (TriageResult)"]
        R["2. Repro Agent (ReproAttempt)"]
        W["3. Test Writer Agent (TestArtifact)"]
        J["4. Independent QA Judge (Contexto Isolado)"]
        P["5. Publish Report"]
    end

    LG --> T
    T -->|"search_existing_issues"| FMCP["FastMCP Server (triage_tools_mcp.py)"]
    T -->|"is_duplicate == True (Early Exit, 0 browser)"| P
    T -->|"Novo relato"| R

    R -->|"Accessibility Snapshots (sem Vision/base64)"| PMCP["Playwright MCP (@playwright/mcp)"]
    PMCP --> APP["Target App (Mini E-Commerce)"]
    R --> W
    W -->|"write_scratch_test + run_repro_test_in_sandbox"| FMCP
    FMCP --> SBX["Sandbox e2e/.scratch/ (Chromium, timeout 45s)"]
    SBX -->|"raw_report + spec + logs/trace (sem CoT)"| J

    J -->|"RETRY e attempt_count < 4"| R
    J -->|"CONFIRMED / ESCALATE ou Hard Limit >= 4"| P
    P -->|"publish_triage_report"| FMCP
    P -->|"JSON + Markdown + Artefatos + Auditoria"| API
```

---

## Decisões de Arquitetura, Governança e Segurança

| Pilar | Implementação | Garantia Prática |
| :--- | :--- | :--- |
| **Multi-tenancy com `X-Tenant-ID`** | [`api/main.py`](api/main.py) + [`api/store.py`](api/store.py) | Modelo Pool com workspaces seed (`default`, `fintech-sandbox`, `demo-qa`), segregação em listagem, detalhe e download de artefatos, retornando `HTTP 404` em tentativas cross-tenant e `HTTP 400` para slugs inválidos. |
| **Context Isolation no QA Judge** | [`orchestrator/agents/qa_judge.py`](orchestrator/agents/qa_judge.py) (`QAJudgeEvidence`) | O juiz **nunca** recebe o *chain-of-thought*, `triage.hypothesis` nem o histórico `attempts` do `Repro Agent`; audita somente `raw_report`, código `.py` e saída/artefatos reais do sandbox. Um guardrail determinístico bloqueia `CONFIRMED` quando `exit_code == 0` ou `timed_out == True`. |
| **Hard Limit Determinístico (`<= 4`)** | [`orchestrator/graph.py`](orchestrator/graph.py) (`route_after_qa_judge`) | O ciclo `Repro -> Test Writer -> QA Judge` é interrompido obrigatoriamente quando `attempt_count >= MAX_REPRO_ATTEMPTS` (`4`), escalando o ticket para `NEEDS_HUMAN_TRIAGE` e impedindo loops infinitos de tokens. |
| **Accessibility Snapshots sem Vision LLM** | [`orchestrator/agents/repro.py`](orchestrator/agents/repro.py) + [`mcp-servers/playwright_mcp.py`](mcp-servers/playwright_mcp.py) | A exploração de tela usa exclusivamente árvores textuais de acessibilidade do `@playwright/mcp` (`browser_snapshot`), sem enviar screenshots em base64 para o LLM. |
| **Early Exit em Duplicatas** | [`orchestrator/graph.py`](orchestrator/graph.py) (`route_after_triage`) + [`mcp-servers/triage_tools_mcp.py`](mcp-servers/triage_tools_mcp.py) | Quando o `Triage Agent` detecta duplicata no backlog via FastMCP (`is_duplicate == True`), o grafo encerra imediatamente como `DUPLICATE` com **0 sessões de navegador**. |
| **Resiliência 100% Free Tier (HTTP 429)** | [`orchestrator/llm_factory.py`](orchestrator/llm_factory.py) (`ResilientLLMRouter`) | Fallback automático entre **Groq** (`llama-3.3-70b-versatile`) e **Google AI Studio / Gemini Flash** (`gemini-2.5-flash`) com respeito a `Retry-After`, backoff exponencial e jitter em erros 429/503. |
| **Strict Msgpack no Checkpointer** | [`orchestrator/graph.py`](orchestrator/graph.py) (`build_checkpoint_serializer`) | `AsyncSqliteSaver` configurado com `JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=...)` restrito apenas aos 5 contratos Pydantic do projeto (`LANGGRAPH_STRICT_MSGPACK=true`), bloqueando desserialização arbitrária. |
| **Defesa contra Path Traversal & Roteamento SPA** | [`api/main.py`](api/main.py), [`api/artifacts.py`](api/artifacts.py) e [`mcp-servers/triage_tools_mcp.py`](mcp-servers/triage_tools_mcp.py) | Middleware ASGI sobre `raw_path` bloqueia `..`, `%2e%2e`, dotfiles e symlinks com `HTTP 403`. O fallback da SPA nunca intercepta `/api/*`, `/health`, `/docs`, `/redoc`, `/openapi.json` ou `/assets/*`. |
| **Rede Interna Docker & Multi-stage Build** | [`docker-compose.yml`](docker-compose.yml) + [`docker/Dockerfile.factory-runner`](docker/Dockerfile.factory-runner) | `target-app-backend` e `target-app-frontend` ficam isolados em `sandbox-net` (`internal: true`, sem portas no host). O Dockerfile compila `frontend/dist` no estágio `node:22-slim` e executa a API como usuário não-root `factory` com `asyncio.Semaphore(1)`. |

---

## Benchmark & Métricas (`evals/`)

A suíte em [`evals/`](evals/) contém **14 cenários estruturados** ([`evals/dataset.json`](evals/dataset.json)) distribuídos em 4 categorias: bugs reais semeados na `target-app` (incluindo variações realistas de redação), tickets duplicados contra o backlog, relatos falsos sobre fluxos saudáveis (alvo: **0% de falsos positivos**) e relatos vagos/ambíguos para validar o Hard Limit. Os mesmos dados alimentam em tempo real a Landing Page (`/`) e o painel `/app/evals`.

### Resultados do Modo Determinístico (`--mode mock`)

> **Transparência metodológica:** os números abaixo provêm de `uv run python -m evals.run_evals --mode mock` ([`evals/results/latest.md`](evals/results/latest.md) · [`evals/results/latest.json`](evals/results/latest.json)), que executa o **grafo real do LangGraph**, o **checkpointer Strict Msgpack real**, a **busca real no backlog via FastMCP** e os **guardrails determinísticos do QA Judge** usando dublês determinísticos de LLM/browser para validação em CI sem consumo de cota.

| Indicador | Resultado (`--mode mock`) | Detalhe |
| :--- | :---: | :--- |
| **Acerto Global de Classificação** | **100.0%** | `14/14` (`expected_status == actual_status`) |
| **Confirmação de Bugs Reais** | **100.0%** | `5/5` (`Bug 1 DESC10`, `Bug 2 % / ' HTTP 500`, `Bug 3 Confirmar Endereço`) |
| **Precisão & Early Exit em Duplicatas** | **100.0%** | `3/3` duplicatas (`ISSUE-001` e `ISSUE-002`) com `attempt_count == 0` e `0` sessões de browser |
| **Falsos Positivos (Relatos Saudáveis)** | **0.0%** | `0/3` (Pix, listagem normal e busca válida por `"Cabo"`) |
| **Escalonamento Seguro (Relatos Vagos)** | **100.0%** | `3/3` em `NEEDS_HUMAN_TRIAGE` respeitando o Hard Limit `4/4` |
| **Média de Tentativas / Cenário** | `1.36` | Hard Limit configurado: `4` |
| **Média de Tokens (simulado)** | `2.814,3` | `2.237,1` input + `577,1` output (referência estrutural de orçamento por estágio) |
| **Latência Média (`mock`)** | `0.14s` | Execução determinística em diretório temporário isolado |

### Como Reproduzir o Benchmark (`mock` e `live`)

```powershell
# 1. Modo determinístico (CI / desenvolvimento: sem chaves de API, sem poluir o repo)
uv run python -m evals.run_evals --mode mock

# 2. Modo LIVE contra a target-app em execução + Groq / Gemini Flash configurados no .env
#    Use --delay-seconds para respeitar os limites TPM do free tier.
uv run python -m evals.run_evals --mode live --delay-seconds 12

# Opcional: rodar apenas um subconjunto de cenários em modo live
uv run python -m evals.run_evals --mode live --scenarios EVAL-BUG-03,EVAL-DUP-01,EVAL-FALSE-01 --delay-seconds 10
```

Os resultados são exportados automaticamente de forma atômica para [`evals/results/latest.json`](evals/results/latest.json) e [`evals/results/latest.md`](evals/results/latest.md).

---

## Quickstart

### Pré-requisito único (para execuções reais com LLM)

Copie o template de variáveis de ambiente e preencha ao menos uma chave gratuita (**Groq** e/ou **Google AI Studio / Gemini Flash**):

```powershell
Copy-Item .env.example .env
# Edite .env e informe GROQ_API_KEY e/ou GEMINI_API_KEY
```

### Caminho 1: Via Docker Compose (Recomendado)

Sobe `target-app-backend`, `target-app-frontend` (isolados na rede interna `sandbox-net`) e `factory-api` (API + SPA React compilada automaticamente via build multi-stage na porta `8000`):

```powershell
docker compose up --build factory-api
```

Acesse **`http://127.0.0.1:8000`** para abrir a Landing Page, **`http://127.0.0.1:8000/app`** para o Application Plane, **`http://127.0.0.1:8000/app/evals`** ou **`/app/governance`** para o Control Plane, e **`http://127.0.0.1:8000/docs`** para a OpenAPI. Para encerrar:

```powershell
docker compose down
```

### Caminho 2: Execução Local com `uv` e Node 22

Pré-requisitos: Python 3.11+ (`3.12` recomendado), [`uv`](https://docs.astral.sh/uv/) e Node.js 22+ (para o build da SPA React e `npx @playwright/mcp@latest`).

```powershell
# 1. Sincronizar dependências Python e instalar Chromium headless do Playwright
uv sync
uv run playwright install chromium

# 2. Compilar o bundle de produção da SPA React (servido automaticamente pelo FastAPI)
npm --prefix frontend ci
npm --prefix frontend run build
```

Em terminais separados:

```powershell
# Terminal 1: Reset do banco SQLite + Back-end da target-app (porta 8001)
uv run python target-app/backend/reset_seed.py
uv run uvicorn main:app --app-dir target-app/backend --host 127.0.0.1 --port 8001
```

```powershell
# Terminal 2: Front-end SPA da target-app (porta 3000)
uv run python target-app/frontend/serve.py
```

```powershell
# Terminal 3: API FastAPI + SPA React unificados (porta 8000)
$env:TARGET_APP_URL = "http://127.0.0.1:3000"
uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Para desenvolvimento frontend com Hot Reload, rode `npm --prefix frontend run dev` em `http://127.0.0.1:5173` (proxy automático para `:8000`). Também é possível disparar execuções diretamente via CLI:

```powershell
uv run python -m orchestrator.cli --report "Ao buscar '%' em /products a vitrine retorna HTTP 500."
```

### Qualidade, Testes e Validação Local

```powershell
npm --prefix frontend run build                  # Typecheck + build Vite de produção
uv run ruff check .                              # Lint Python
uv run ruff format --check .                     # Formatação Python
uv run pytest -m "not e2e and not live_llm" -v   # Suíte unitária rápida (sem browser / LLM)
uv run pytest -v                                 # Suíte completa (unitários + E2E Playwright)
docker compose config --quiet                    # Validação da topologia Docker Compose
```

---

## Deploy na Nuvem (Vercel + Render Free)

O projeto pode ser publicado gratuitamente em poucos minutos usando o **Cloud Demo Mode** (sem consumo de chaves LLM e sem Chromium no servidor gratuito de 512 MB):

1. **Back-end no Render Free (`render.yaml`):**
   - Conecte este repositório como *Blueprint* no Render. O arquivo [`render.yaml`](render.yaml) provisiona o serviço `autotriage-api` a partir da imagem leve [`docker/Dockerfile.cloud-demo`](docker/Dockerfile.cloud-demo) (`python:3.12-slim`, usuário não-root, `PORT` dinâmico e healthcheck em `/health`).
   - Variáveis pré-configuradas: `PUBLIC_DEMO_MODE=true` (popula 4 execuções iniciais nos 3 workspaces e executa novas submissões de forma determinística assíncrona), `RATE_LIMIT_REPORTS_PER_MINUTE=5` e `ALLOWED_TARGET_HOSTS` contra SSRF.
2. **Front-end na Vercel (`frontend/vercel.json`):**
   - Importe o repositório na Vercel com **Root Directory** definido como `frontend`. O arquivo [`frontend/vercel.json`](frontend/vercel.json) aplica o rewrite SPA (`/(.*)` para `/index.html`) para rotas profundas como `/app/governance`.
   - Defina a variável de ambiente `VITE_API_BASE_URL` apontando para a URL pública do Render (exemplo: `https://autotriage-api.onrender.com`), conforme [`frontend/.env.example`](frontend/.env.example).
3. **Autorização CORS:**
   - Após obter a URL final da Vercel, atualize `CORS_ORIGINS` no painel do Render com a origem pública do front-end (separada por vírgula se houver múltiplos domínios).
   - A Landing Page dispara aquecimento silencioso em `/health` ao abrir, e o Application Plane exibe recuperação automática caso o servidor esteja saindo de hibernação (Cold Start).

---

## Estrutura do Repositório

```text
autotriage-repro-factory/
├── .github/workflows/ci.yml        # Pipeline CI (Build SPA Node 22 + Ruff + Unitários + E2E Sandbox)
├── AGENTS.md                       # Diretrizes globais e contratos anti-alucinação
├── README.md                       # Este documento executivo
├── docker-compose.yml              # Topologia isolada (sandbox-net internal + factory-api)
├── docker/                         # Dockerfiles (multi-stage frontend-builder + factory-runner/api)
├── api/                            # API FastAPI multi-tenant (X-Tenant-ID, Control Plane, entrega SPA)
├── frontend/                       # SPA React 19 + Vite + Tailwind v4 + Recharts (Landing, App, Control Plane)
├── orchestrator/                   # Grafo LangGraph, roteador LLM 429-fallback e 4 agentes
│   └── agents/                     # triage.py, repro.py, test_writer.py, qa_judge.py
├── mcp-servers/                    # Servidor FastMCP (triage_tools_mcp.py) e wrapper Playwright MCP
├── target-app/                     # Mini E-Commerce autocontido com cenários semeados + reset_seed.py
├── evals/                          # Dataset (14 cenários), CLI mock/live e resultados (latest.json/.md)
├── scripts/                        # Utilitários reprodutíveis (captura de previews em docs/assets/)
├── docs/                           # PDD oficial e ativos de marca (autotriage-logo.svg, landing-preview.png, dashboard-preview.png)
├── e2e/.scratch/                   # Sandbox descartável para specs .py e artefatos Playwright
└── tests/                          # Suíte Pytest (fundação, target-app, MCP, orquestrador, API, SaaS, evals)
```

---

## Documentação de Referência

- **[`docs/PDD.md`](docs/PDD.md):** Blueprint oficial do produto, contratos Pydantic v2, cenários semeados e roadmap incremental.
- **[`AGENTS.md`](AGENTS.md):** Regras inegociáveis de arquitetura, governança de custo e manutenção orientada a causa raiz.
- **[`api/README.md`](api/README.md):** Guia detalhado da API multi-tenant, header `X-Tenant-ID`, endpoints do Control Plane e entrega da SPA.
- **[`target-app/README.md`](target-app/README.md):** Guia do Mini E-Commerce alvo, rotas acessíveis e mapa dos bugs semeados.
- **[`evals/results/latest.md`](evals/results/latest.md):** Relatório detalhado da última execução do benchmark por categoria e por cenário.
