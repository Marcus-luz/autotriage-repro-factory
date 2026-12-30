# Target App — Mini E-Commerce (Fase 1)

Aplicação web autocontida usada como alvo de reprodução para o **AutoTriage & Repro Factory**.

- **Back-end:** FastAPI + SQLite em `http://localhost:8001` (`target-app/backend/`)
- **Front-end:** HTML/CSS/JS acessível servido em `http://localhost:3000` (`target-app/frontend/`)

---

## Como rodar localmente

A partir da raiz do repositório:

1. **Instalar/sincronizar dependências (uma vez):**
   ```powershell
   uv sync
   ```

2. **Restaurar o banco SQLite para o estado limpo:**
   ```powershell
   uv run python target-app/backend/reset_seed.py
   ```

3. **Subir o back-end (Terminal 1 — porta `8001`):**
   ```powershell
   uv run uvicorn main:app --app-dir target-app/backend --host 127.0.0.1 --port 8001 --reload
   ```

4. **Subir o front-end (Terminal 2 — porta `3000`):**
   ```powershell
   uv run python target-app/frontend/serve.py
   ```

5. **Acessar no navegador:**
   - Catálogo: `http://localhost:3000/products`
   - Carrinho: `http://localhost:3000/cart`
   - Perfil: `http://localhost:3000/profile`
   - Checkout: `http://localhost:3000/checkout`
   - Health check da API: `http://localhost:8001/health`

---

## Cenários Semeados (Seção 5 do `docs/PDD.md`)

| # | Tipo | Rota | Comportamento Semeado |
| :--- | :--- | :--- | :--- |
| **1** | Bug Lógico | `/cart` e `/checkout` | Aplicar o cupom `DESC10` (`R$ 10,00`) repetidas vezes não bloqueia reutilização e permite total negativo (ex.: `-R$ 5,00`) sem erro na tela. |
| **2** | Bug Back-end (HTTP 500) | `/products` | Buscar produtos contendo `%` ou `'` retorna HTTP `500 Internal Server Error` na API `/api/products`. |
| **3** | Bug UI / Evento | `/profile` | O botão **Confirmar Endereço** renderiza normalmente, mas não possui handler de clique funcional (não envia requisição nem exibe feedback). |
| **5** | Fluxo Saudável (Falso Relato) | `/checkout` | Pagamento via **Pix** funciona normalmente: botão **Pagar com Pix** cria o pedido (`HTTP 201`), gera código Pix Copia e Cola e confirma na tela. |

> Execute `uv run python target-app/backend/reset_seed.py` antes de cada bateria de testes para restaurar os 6 produtos, o perfil padrão (`Ana Silva`) e 1 item inicial (`Cabo USB-C Trançado 2m — R$ 15,00`) no carrinho.
