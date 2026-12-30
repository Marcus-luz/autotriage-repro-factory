# AGENTS.md — Diretrizes Globais do Projeto AutoTriage & Repro Factory

> **LEIA ANTES DE QUALQUER AÇÃO.** Este arquivo define as regras inegociáveis para agentes construtores (como Antigravity/IDE) e para os agentes em tempo de execução da fábrica.

---

## 1. Separação de Papéis (Regra Anti-Confusão)

- **Agente Construtor (IDE / Antigravity):** Atua apenas escrevendo, refatorando e testando o código-fonte deste repositório.
- **Agentes do Produto (Runtime):** Rodam de forma 100% independente da IDE usando Python, LangGraph, FastMCP, Playwright MCP e APIs gratuitas (Groq / Gemini Flash).
- **PROIBIDO:** Criar dependências que exijam a IDE aberta ou ferramentas proprietárias pagas para o sistema funcionar.

---

## 2. Restrições Rígidas de Arquitetura (Anti-Alucinação)

1. **Stack 100% Gratuita:**
   - **USE APENAS:** Groq API (free tier), Google AI Studio / Gemini Flash (free tier), Python 3.11+, LangGraph, Pydantic v2, `langchain-mcp-adapters`, FastMCP, `@playwright/mcp`, FastAPI, SQLite/PostgreSQL, Docker e React/Next.js.
   - **Resiliência em Free Tiers:** Implemente fallback automático em erros HTTP 429/rate-limit entre provedores gratuitos (ex.: Groq → Gemini Flash).
   - **NUNCA** introduza OpenAI paga, Anthropic paga, Pinecone, LangSmith pago ou serviços pagos de cloud sem solicitação explícita.
2. **Navegação sem Vision LLM:**
   - A navegação do `Repro Agent` **DEVE** usar *Accessibility Snapshots* do `@playwright/mcp`. Não envie screenshots em base64 para o LLM durante a exploração de tela.
   - **Early Exit em Duplicatas:** Se o `Triage Agent` identificar duplicata contra o backlog (`data/mock_backlog.json` ou banco configurado) com `is_duplicate == True`, o fluxo **DEVE** encerrar imediatamente sem abrir o navegador.
3. **Contratos Tipados Obrigatórios:**
   - Toda comunicação entre nós do LangGraph **DEVE** respeitar os modelos Pydantic definidos em `docs/PDD.md` (`TriageResult`, `ReproAttempt`, `QAVerdict`, `FactoryState`). Não use dicionários soltos sem validação.
4. **Hard Limit Determinístico:**
   - O loop `Repro -> Test Writer -> QA Judge` **DEVE** ser interrompido obrigatoriamente quando `attempt_count >= 4` (configurável via `MAX_REPRO_ATTEMPTS=4`), escalando o ticket para `needs-human-triage`.
5. **Isolamento Estrito do Independent QA Judge:**
   - O nó `qa_judge` **NUNCA** pode receber o histórico de mensagens (*chain-of-thought*) do `Repro Agent` ou do `Test Writer Agent`.
   - Ele **DEVE** receber exclusivamente: `raw_report`, conteúdo do arquivo `.spec` gerado e logs/trace da execução no sandbox.
6. **Sandbox de Testes Descartáveis:**
   - Testes gerados por IA **DEVEM** ser gravados exclusivamente dentro de `e2e/.scratch/`.
   - **NUNCA** sobrescreva testes unitários ou suítes principais fora dessa pasta.

---

## 3. Regras de Execução para o Agente Construtor

- **Escopo por Fase:** Execute estritamente a fase solicitada pelo usuário (conforme Seção 7 do `docs/PDD.md`). Não antecipe código de fases futuras.
- **Ferramentas Antes de Prompts:** Não implemente agentes LangGraph (Fase 3) antes que a `target-app` (Fase 1) e o servidor `FastMCP` (Fase 2) estejam validados de forma determinística.
- **Sem Segredos no Código:** Nunca faça hardcode de chaves de API. Use sempre variáveis de ambiente documentadas em `.env.example`.
- **Acessibilidade na `target-app`:** Todos os elementos interativos da `target-app` devem ter `role`, `label` ou texto acessível claro para garantir seletores determinísticos nos snapshots do Playwright MCP.

---

## 4. Padrões de Código e Qualidade

- **Python:** Tipagem estática completa (`type hints`), formatação e lint com `ruff`, testes unitários com `pytest`.
- **Playwright:** Configurar `trace: 'retain-on-failure'`, `video: 'retain-on-failure'` e `screenshot: 'only-on-failure'`, com timeout máximo de 45s por execução no sandbox.
- **Commits e Mudanças:** Mantenha alterações pequenas, verificáveis e acompanhadas de instruções claras de como rodar e testar a fase entregue.

---

## 5. Regra de Ouro da Manutenção

Sempre que um cenário de benchmark (`evals/`) falhar ou gerar falso positivo, **não mascare o erro com gambiarra no prompt**: registre a causa raiz, ajuste o contrato/ferramenta MCP ou atualize este `AGENTS.md` para que a fábrica não repita a falha.
