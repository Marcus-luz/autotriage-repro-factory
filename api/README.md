# AutoTriage & Repro Factory: API Multi-Tenant e Entrega SPA (`api/`)

Camada HTTP assíncrona (FastAPI + `aiosqlite`) que expõe os endpoints REST v1 (Application Plane + Control Plane), aplica isolamento multi-tenant via `X-Tenant-ID` e serve diretamente o build de produção da SPA React (`frontend/dist/`) em `http://127.0.0.1:8000`.

---

## Arquitetura e Garantias Operacionais

- **Isolamento Multi-Tenant (`X-Tenant-ID`):** o cabeçalho opcional `X-Tenant-ID` segmenta listagem, detalhe e download de artefatos por workspace (`default`, `fintech-sandbox`, `demo-qa`). Tentativas de acesso cross-tenant retornam `HTTP 404` (sem vazar existência) e slugs inválidos retornam `HTTP 400`.
- **Entrega SPA Segura (`frontend/dist/`):** `/` e as rotas de cliente (`/app`, `/app/new`, `/app/runs/:id`, `/app/evals`, `/app/governance`) devolvem `frontend/dist/index.html`, enquanto `/assets/*` serve os bundles estáticos do Vite. O fallback nunca intercepta `/api/*`, `/health`, `/docs`, `/redoc`, `/openapi.json` ou `/assets/*`, garantindo respostas `HTTP 404` em JSON para endpoints inexistentes.
- **Isolamento de Conexões SQLite:** cada leitura HTTP ou transição de etapa em background abre e fecha sua própria conexão `aiosqlite` (`WAL` + `busy_timeout=5000`), sem reutilizar sessões atreladas ao ciclo de vida do request.
- **Serialização Determinística (`asyncio.Semaphore(1)`):** jobs concorrentes são aceitos imediatamente com `HTTP 202 Accepted` (`QUEUED`) e executados um por vez contra a `target-app`, evitando *race conditions* no reset determinístico do banco (`reset_seed.py` / `POST /api/reset`).
- **Ciclo de Vida (`lifespan`):** inicializa as tabelas `workspaces` e `api_reports` (com migração idempotente de `tenant_id` e seed dos 3 workspaces), reconcilia eventuais jobs órfãos como `FAILED`, instancia o semáforo no event loop ativo e drena tarefas no shutdown.
- **Entrega Blindada de Artefatos:** `GET /api/v1/reports/{report_id}/artifacts/{artifact_name}` serve exclusivamente artefatos registrados para aquele `report_id` e `tenant_id` dentro de `data/reports/` e `e2e/.scratch/`, bloqueando `..`, payloads URL-encoded (`%2e%2e`), dotfiles (`.env`), symlinks, caminhos absolutos e acesso cross-report (`HTTP 403`).

---

## 1. Como Rodar Localmente (API + SPA React + Target App)

Pré-requisitos: `uv` instalado, dependências Python sincronizadas (`uv sync`), Chromium do Playwright instalado (`uv run playwright install chromium`), Node.js 22+ e `.env` configurado com `GROQ_API_KEY` e/ou `GEMINI_API_KEY`.

### Passo 1: Compilar o build de produção da SPA (`frontend/dist/`)

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

### Passo 2: Inicializar e subir a `target-app` (Terminais 1 e 2)

```powershell
# Terminal 1: reset determinístico do SQLite + Back-end da target-app (porta 8001)
uv run python target-app/backend/reset_seed.py
uv run uvicorn main:app --app-dir target-app/backend --host 127.0.0.1 --port 8001
```

```powershell
# Terminal 2: Front-end SPA da target-app (porta 3000)
uv run python target-app/frontend/serve.py
```

### Passo 3: Subir a API FastAPI + SPA Unificados (Terminal 3)

```powershell
# Terminal 3: API FastAPI + SPA React na porta 8000
$env:TARGET_APP_URL = "http://127.0.0.1:3000"
uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Abra **`http://127.0.0.1:8000`** no navegador (Landing Page), **`http://127.0.0.1:8000/app`** (Application Plane), **`http://127.0.0.1:8000/app/evals`** ou **`/app/governance`** (Control Plane) ou **`http://127.0.0.1:8000/docs`** (OpenAPI interativa).

---

## 2. Como Rodar via Docker Compose (`factory-api`)

O build multi-stage de `docker/Dockerfile.factory-runner` compila `frontend/dist` automaticamente com `node:22-slim`, sobe a `target-app` isolada em `sandbox-net` (`internal: true`) e publica apenas `8000:8000` para API + SPA:

```powershell
docker compose up --build factory-api
```

Em seguida, acesse **`http://127.0.0.1:8000`**. Para encerrar:

```powershell
docker compose down
```

---

## 3. Endpoints Principais

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/` e `/app/*` | Serve a SPA React (`frontend/dist/index.html`) e assets estáticos em `/assets/*` |
| `GET` | `/health` | Saúde da API, `execution_mode` (`cloud_demo` ou `live_sandbox`), `max_repro_attempts`, `target_app_url`, jobs ativos e na fila |
| `GET` | `/api/v1/presets` | Lista os 5 cenários prontos do PDD (`raw_report` + comportamento esperado) |
| `GET` | `/api/v1/workspaces` | Lista os workspaces multi-tenant com plano, modelo de isolamento e agregados |
| `GET` | `/api/v1/evals/latest` | Retorna métricas e resultados dos 14 cenários de `evals/results/latest.json` |
| `GET` | `/api/v1/governance/summary` | Consolida consumo por tenant, taxa de Early Exit, políticas ativas e auditoria global |
| `POST` | `/api/v1/reports` | Enfileira um relato (`QUEUED`) no tenant de `X-Tenant-ID` e retorna `202 Accepted` |
| `GET` | `/api/v1/reports` | Lista execuções recentes do tenant ativo (mais novas primeiro) |
| `GET` | `/api/v1/reports/{report_id}` | Detalhe completo da execução do tenant ativo, `stage_history`, veredito e artefatos |
| `GET` | `/api/v1/reports/{report_id}/artifacts/{artifact_name}` | Download seguro de artefato exclusivo do `report_id` e `tenant_id` |

### Exemplo Rápido via CLI (`curl`)

```bash
# Disparar triagem assíncrona no workspace PampaPay Fintech (retorna HTTP 202 imediatamente)
curl -i -X POST http://127.0.0.1:8000/api/v1/reports \
  -H "Content-Type: application/json" \
  -H "X-Tenant-ID: fintech-sandbox" \
  -d '{"raw_report": "Ao buscar % em /products a tela retorna erro HTTP 500."}'

# Consultar progresso / veredito com o mesmo X-Tenant-ID
curl -s http://127.0.0.1:8000/api/v1/reports/<REPORT_ID> \
  -H "X-Tenant-ID: fintech-sandbox"
```

---

## 4. Variáveis de Ambiente Relevantes

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `FACTORY_DB_PATH` | `./data/factory.db` | Caminho do banco SQLite das tabelas `workspaces` e `api_reports` |
| `CORS_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8000,...` | Lista de origens permitidas no CORS separadas por vírgula (fallback para `FACTORY_CORS_ORIGINS`) |
| `ALLOWED_TARGET_HOSTS` | `127.0.0.1,localhost,target-app-frontend,target-app-backend` | Allowlist de hosts permitidos em `target_url` para proteção contra SSRF |
| `RATE_LIMIT_REPORTS_PER_MINUTE` | `10` | Limite por IP em janela deslizante para `POST /api/v1/reports` (`0` desativa; `5` no `render.yaml`) |
| `PUBLIC_DEMO_MODE` | `false` | Ativa auto-seed idempotente de 4 execuções nos 3 workspaces e pipeline determinístico sem Chromium/LLM |
| `TARGET_APP_URL` | `http://127.0.0.1:3000` | URL padrão da `target-app` quando `target_url` é omitido no `POST` |
| `MAX_REPRO_ATTEMPTS` | `4` | Hard Limit determinístico de tentativas de reprodução |
| `LANGGRAPH_STRICT_MSGPACK` | `true` | Restringe desserialização do checkpointer aos 5 contratos Pydantic |
| `SANDBOX_TEST_TIMEOUT_SECONDS` | `45` | Timeout rígido por execução de teste no sandbox |
| `TRIAGE_REPORTS_DIR` | `./data/reports` | Diretório permitido para relatórios `.md` e `.json` publicados |
| `E2E_SCRATCH_DIR` | `./e2e/.scratch` | Sandbox permitido para specs `.py` descartáveis e artefatos Playwright |
