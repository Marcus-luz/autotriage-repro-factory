# Triage Report: REP-DEMO-2026-BUG2

- **Report ID:** `REP-DEMO-2026-BUG2`
- **Status:** `CONFIRMED`
- **Severity:** `high`
- **Target Route:** `/products`
- **Attempts:** `1 / 4`

## Summary

Bug confirmado de forma reproduzivel apos 1 tentativa (exit_code=1). A consulta `GET /api/products?q=%25` retornou HTTP 500 Internal Server Error e exibiu alerta de falha na vitrine de produtos.

## QA Judge Verdict (Isolated Context)

- **Decision:** `CONFIRMED`
- **Evidence:** O teste `test_repro_bug2_percent_500.py` falhou determinísticamente na assercao de HTTP 200 com `trace.zip` e screenshot retidos em falha.
