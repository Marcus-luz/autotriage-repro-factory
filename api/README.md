# AutoTriage & Repro Factory — API Assíncrona & Dashboard (`api/`)

Camada HTTP assíncrona (FastAPI + `aiosqlite`) que expõe os endpoints REST v1 da fábrica e serve diretamente o **Console de Observabilidade (`dashboard/`)** em `http://127.0.0.1:8000` sem necessidade de servidor Node/Vite separado.

---

## Arquitetura e Garantias Operacionais

- **Isolamento de Conexões SQLite:** cada leitura HTTP ou transição de etapa em background abre e fecha sua própria conexão `aiosqlite` (`WAL` + `busy_timeout=5000`), sem reutilizar sessões atreladas ao ciclo de vida do request.
- **Serialização Determinística (`asyncio.Semaphore(1)`):** jobs concorrentes são aceitos imediatamente com `HTTP 202 Accepted` (`QUEUED`) e executados um por vez contra a `target-app`, evitando *race conditions* no reset determinístico do banco (`reset_seed.py` / `POST /api/reset`).
- **Ciclo de Vida (`lifespan`):** inicializa a tabela `api_reports`, reconcilia eventuais jobs órfãos de execuções anteriores como `FAILED`, instancia o semáforo no event loop ativo e cancela/drena tarefas em andamento com segurança no shutdown.
- **Entrega Blindada de Artefatos:** `GET /api/v1/reports/{report_id}/artifacts/{artifact_name}` serve exclusivamente artefatos registrados para aquele `report_id` dentro de `data/reports/` e `e2e/.scratch/`, bloqueando `..`, payloads URL-encoded (`%2e%2e`), dotfiles (`.env`), symlinks, caminhos absolutos e artefatos pertencentes a outros relatórios (`HTTP 403`).

---

## 1. Como Rodar Localmente (API + Dashboard + Target App)

Pré-requisitos: `uv` instalado, dependências sincronizadas (`uv sync`), Chromium do Playwright instalado (`uv run playwright install chromium`), Node.js 20+ (`npx @playwright/mcp@latest`) e `.env` configurado com `GROQ_API_KEY` e/ou `GEMINI_API_KEY`.

### Passo 1 — Inicializar e subir a `target-app` (Terminais 1 e 2)

```powershell
# Terminal 1: reset determinístico do SQLite + Back-end da target-app (porta 8001)
uv run python target-app/backend/reset_seed.py
uv run uvicorn main:app --app-dir target-app/backend --host 127.0.0.1 --port 8001
```

```powershell
# Terminal 2: Front-end SPA da target-app (porta 3000)
uv run python target-app/frontend/serve.py
```

### Passo 2 — Subir a API + Dashboard da Fábrica (Terminal 3)

```powershell
# Terminal 3: API FastAPI + Dashboard unificados na porta 8000
$env:TARGET_APP_URL = "http://127.0.0.1:3000"
uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Abra **`http://127.0.0.1:8000`** no navegador para usar o Dashboard (ou acesse `http://127.0.0.1:8000/docs` para a documentação OpenAPI interativa).

---

## 2. Como Rodar via Docker Compose (`factory-api`)

O serviço `factory-api` sobe a `target-app` isolada na rede interna `sandbox-net` (sem expor portas da `target-app` no host) e publica apenas `8000:8000` para API + Dashboard:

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
| `GET` | `/` | Serve o Console de Observabilidade (`dashboard/index.html`) |
| `GET` | `/health` | Saúde da API, `max_repro_attempts`, `target_app_url`, jobs ativos e na fila |
| `GET` | `/api/v1/presets` | Lista os 5 cenários prontos do PDD (`raw_report` + comportamento esperado) |
| `POST` | `/api/v1/reports` | Enfileira um relato (`QUEUED`) e retorna `202 Accepted` com `report_id` |
| `GET` | `/api/v1/reports` | Lista execuções recentes (mais novas primeiro) com tokens e tentativas |
| `GET` | `/api/v1/reports/{report_id}` | Detalhe completo da execução, `stage_history`, veredito e lista de artefatos |
| `GET` | `/api/v1/reports/{report_id}/artifacts/{artifact_name}` | Download seguro de artefato exclusivo do `report_id` (`.md`, `.json`, `.py`, `.png`, `.zip`, `.webm`) |

### Exemplo Rápido via CLI (`curl`)

```bash
# Disparar triagem assíncrona (retorna HTTP 202 imediatamente)
curl -i -X POST http://127.0.0.1:8000/api/v1/reports \
  -H "Content-Type: application/json" \
  -d '{"raw_report": "Ao buscar % em /products a tela retorna erro HTTP 500."}'

# Consultar progresso / veredito
curl -s http://127.0.0.1:8000/api/v1/reports/<REPORT_ID>
```

---

## 4. Variáveis de Ambiente Relevantes

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `FACTORY_DB_PATH` | `./data/factory.db` | Caminho do banco SQLite da tabela `api_reports` (fallback para `DATABASE_URL`) |
| `FACTORY_CORS_ORIGINS` | `http://127.0.0.1:8000,http://localhost:8000,...` | Lista de origens permitidas no CORS separadas por vírgula |
| `TARGET_APP_URL` | `http://127.0.0.1:3000` | URL padrão da `target-app` quando `target_url` é omitido no `POST` |
| `MAX_REPRO_ATTEMPTS` | `4` | Hard Limit determinístico de tentativas de reprodução |
| `TRIAGE_REPORTS_DIR` | `./data/reports` | Diretório permitido para relatórios `.md` e `.json` publicados |
| `E2E_SCRATCH_DIR` | `./e2e/.scratch` | Sandbox permitido para specs `.py` descartáveis e artefatos Playwright |
