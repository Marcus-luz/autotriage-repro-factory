/* AutoTriage Store — Front-end acessível em Vanilla JS (Fase 1) */

const API_BASE = (window.__TARGET_APP_API_URL__ || "http://localhost:8001").replace(/\/$/, "");

const appState = {
  searchQuery: "",
  sortOrder: "default",
  cartCount: 0,
  lastOrder: null,
};

function formatBRL(value) {
  const num = Number(value);
  const abs = Math.abs(num).toFixed(2).replace(".", ",");
  return num < 0 ? `-R$ ${abs}` : `R$ ${abs}`;
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function announce(message) {
  const region = document.getElementById("global-status");
  if (region) {
    region.textContent = message;
  }
}

function getNormalizedRoute(pathname) {
  const clean = (pathname || "/").replace(/\/+$/, "") || "/";
  if (clean === "/") {
    return "/products";
  }
  if (["/products", "/cart", "/profile", "/checkout"].includes(clean)) {
    return clean;
  }
  return "/products";
}

function updateNavState(route) {
  document.querySelectorAll(".nav-link").forEach((link) => {
    const linkRoute = link.getAttribute("data-route");
    if (linkRoute === route) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

function updateCartBadge(cart) {
  const totalQty = (cart.items || []).reduce((acc, item) => acc + Number(item.quantity || 0), 0);
  appState.cartCount = totalQty;
  const cartLink = document.getElementById("nav-cart-link");
  if (cartLink) {
    cartLink.textContent = totalQty > 0 ? `Carrinho (${totalQty})` : "Carrinho";
  }
}

async function apiRequest(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  let data = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await response.json();
  } else {
    data = await response.text();
  }

  if (!response.ok) {
    const detail =
      data && typeof data === "object" && data.detail
        ? data.detail
        : `Erro HTTP ${response.status}`;
    const err = new Error(detail);
    err.status = response.status;
    err.payload = data;
    throw err;
  }

  return data;
}

async function refreshCartBadge() {
  try {
    const cart = await apiRequest("/api/cart");
    updateCartBadge(cart);
    return cart;
  } catch (err) {
    console.error("Falha ao atualizar resumo do carrinho:", err);
    return null;
  }
}

function navigateTo(route) {
  const target = getNormalizedRoute(route);
  if (window.location.pathname !== target) {
    window.history.pushState({}, "", target);
  }
  renderRoute(target);
}

/* ============================================================================
 * VIEW 1: CATÁLOGO (/products) — inclui Bug 2 (HTTP 500 com % ou ')
 * ========================================================================== */
async function renderCatalog(root) {
  root.innerHTML = `
    <section aria-labelledby="catalog-heading">
      <div class="page-header">
        <h1 id="catalog-heading">Catálogo de Produtos</h1>
        <p class="page-subtitle">Busque itens disponíveis e adicione ao seu carrinho.</p>
      </div>

      <form id="search-form" role="search" aria-label="Busca de produtos" class="card toolbar">
        <div class="field">
          <label for="product-search">Buscar produtos</label>
          <input
            id="product-search"
            name="q"
            type="search"
            value="${escapeHtml(appState.searchQuery)}"
            placeholder="Digite o nome ou categoria do produto..."
          />
        </div>

        <div class="field" style="max-width: 220px;">
          <label for="product-sort">Ordenar por</label>
          <select id="product-sort" name="sort">
            <option value="default" ${appState.sortOrder === "default" ? "selected" : ""}>Relevância</option>
            <option value="price_asc" ${appState.sortOrder === "price_asc" ? "selected" : ""}>Menor preço</option>
            <option value="price_desc" ${appState.sortOrder === "price_desc" ? "selected" : ""}>Maior preço</option>
          </select>
        </div>

        <button type="submit" class="btn btn-primary">Buscar</button>
        <button type="button" id="clear-search-btn" class="btn btn-secondary">Limpar busca</button>
      </form>

      <div id="catalog-feedback" aria-live="polite"></div>
      <div id="product-list" class="product-grid" aria-label="Lista de produtos">
        <p>Carregando produtos...</p>
      </div>
    </section>
  `;

  const searchForm = document.getElementById("search-form");
  const searchInput = document.getElementById("product-search");
  const sortSelect = document.getElementById("product-sort");
  const clearBtn = document.getElementById("clear-search-btn");
  const feedbackEl = document.getElementById("catalog-feedback");
  const listEl = document.getElementById("product-list");

  async function loadProducts() {
    feedbackEl.innerHTML = "";
    const params = new URLSearchParams();
    if (appState.searchQuery !== "") {
      params.set("q", appState.searchQuery);
    }
    if (appState.sortOrder !== "default") {
      params.set("sort", appState.sortOrder);
    }
    const queryString = params.toString() ? `?${params.toString()}` : "";

    try {
      const products = await apiRequest(`/api/products${queryString}`);
      if (!products.length) {
        listEl.innerHTML = `<p class="card">Nenhum produto encontrado para a busca informada.</p>`;
        return;
      }

      listEl.innerHTML = products
        .map(
          (product) => `
          <article class="card product-card" aria-label="${escapeHtml(product.name)}">
            <div>
              <span class="product-category">${escapeHtml(product.category)}</span>
              <h2>${escapeHtml(product.name)}</h2>
              <p class="product-desc">${escapeHtml(product.description)}</p>
            </div>
            <div>
              <p class="product-price">${formatBRL(product.price)}</p>
              <button
                type="button"
                class="btn btn-primary btn-add-cart"
                data-product-id="${product.id}"
                data-product-name="${escapeHtml(product.name)}"
                aria-label="Adicionar ${escapeHtml(product.name)} ao carrinho"
              >
                Adicionar ao Carrinho
              </button>
            </div>
          </article>
        `
        )
        .join("");

      listEl.querySelectorAll(".btn-add-cart").forEach((button) => {
        button.addEventListener("click", async () => {
          const productId = Number(button.getAttribute("data-product-id"));
          const productName = button.getAttribute("data-product-name") || "Produto";
          try {
            const cart = await apiRequest("/api/cart/items", {
              method: "POST",
              body: JSON.stringify({ product_id: productId, quantity: 1 }),
            });
            updateCartBadge(cart);
            feedbackEl.innerHTML = `
              <div role="status" class="alert alert-success">
                ${escapeHtml(productName)} adicionado ao carrinho.
              </div>
            `;
            announce(`${productName} adicionado ao carrinho.`);
          } catch (err) {
            console.error("Erro ao adicionar produto ao carrinho:", err);
            feedbackEl.innerHTML = `
              <div role="alert" class="alert alert-error">
                Não foi possível adicionar o produto ao carrinho: ${escapeHtml(err.message)}
              </div>
            `;
          }
        });
      });
    } catch (err) {
      // Bug 2: HTTP 500 ao buscar com '%' ou "'"
      console.error(`Erro HTTP ${err.status || "desconhecido"} ao buscar produtos:`, err.message);
      listEl.innerHTML = "";
      feedbackEl.innerHTML = `
        <div role="alert" class="alert alert-error">
          Erro interno do servidor (HTTP ${err.status || 500}): ${escapeHtml(err.message)}
        </div>
      `;
    }
  }

  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    appState.searchQuery = searchInput.value;
    appState.sortOrder = sortSelect.value;
    loadProducts();
  });

  sortSelect.addEventListener("change", () => {
    appState.sortOrder = sortSelect.value;
    loadProducts();
  });

  clearBtn.addEventListener("click", () => {
    appState.searchQuery = "";
    searchInput.value = "";
    loadProducts();
  });

  await loadProducts();
}

/* ============================================================================
 * BLOCO REUTILIZÁVEL DE CUPOM (/cart e /checkout) — Bug 1 (DESC10 cumulativo)
 * ========================================================================== */
function renderCouponSectionHtml(cart, feedbackHtml = "") {
  const couponsHtml = (cart.applied_coupons || []).length
    ? `
      <ul class="coupon-list" aria-label="Cupons aplicados">
        ${cart.applied_coupons
          .map(
            (c) => `
          <li class="coupon-tag">${escapeHtml(c.code)} (-${formatBRL(c.discount_amount)})</li>
        `
          )
          .join("")}
      </ul>
    `
    : `<p class="page-subtitle">Nenhum cupom aplicado.</p>`;

  return `
    <div class="coupon-block">
      <form id="coupon-form" class="coupon-form" aria-label="Aplicar cupom de desconto">
        <div class="field">
          <label for="coupon-input">Cupom de desconto</label>
          <input
            id="coupon-input"
            name="code"
            type="text"
            placeholder="Ex.: DESC10"
            autocomplete="off"
          />
        </div>
        <button type="submit" class="btn btn-secondary">Aplicar Cupom</button>
      </form>
      <div id="coupon-feedback" aria-live="polite">${feedbackHtml}</div>
      ${couponsHtml}
    </div>
  `;
}

function bindCouponForm(onUpdated) {
  const form = document.getElementById("coupon-form");
  const input = document.getElementById("coupon-input");
  const feedbackEl = document.getElementById("coupon-feedback");
  if (!form || !input) {
    return;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = input.value.trim();
    if (!code) {
      feedbackEl.innerHTML = `<div role="alert" class="alert alert-error">Informe um código de cupom.</div>`;
      return;
    }

    try {
      const updatedCart = await apiRequest("/api/cart/coupon", {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      updateCartBadge(updatedCart);
      // SEEDED BUG 1: nenhum alerta ou bloqueio mesmo quando o total fica negativo.
      const successMessage = `<div role="status" class="alert alert-success">Cupom ${escapeHtml(
        code.toUpperCase()
      )} aplicado com sucesso.</div>`;
      announce(`Cupom ${code.toUpperCase()} aplicado. Novo total: ${formatBRL(updatedCart.total)}.`);
      onUpdated(updatedCart, successMessage);
    } catch (err) {
      feedbackEl.innerHTML = `<div role="alert" class="alert alert-error">${escapeHtml(
        err.message
      )}</div>`;
    }
  });
}

/* ============================================================================
 * VIEW 2: CARRINHO (/cart) — inclui Bug 1 (Cupom DESC10 cumulativo)
 * ========================================================================== */
async function renderCart(root, couponFeedbackHtml = "") {
  const cart = await apiRequest("/api/cart");
  updateCartBadge(cart);

  const itemsHtml = cart.items.length
    ? `
      <ul class="cart-list" aria-label="Itens no carrinho">
        ${cart.items
          .map(
            (item) => `
          <li class="cart-item">
            <div>
              <strong>${escapeHtml(item.name)}</strong>
              <div class="page-subtitle">
                Quantidade: ${item.quantity} × ${formatBRL(item.unit_price)} = ${formatBRL(
                  item.line_total
                )}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-danger btn-remove-item"
              data-item-id="${item.id}"
              aria-label="Remover ${escapeHtml(item.name)} do carrinho"
            >
              Remover
            </button>
          </li>
        `
          )
          .join("")}
      </ul>
    `
    : `
      <p>Seu carrinho está vazio.</p>
      <div class="actions-row">
        <a href="/products" data-route="/products" class="btn btn-primary">Ver Catálogo</a>
      </div>
    `;

  root.innerHTML = `
    <section aria-labelledby="cart-heading">
      <div class="page-header">
        <h1 id="cart-heading">Seu Carrinho</h1>
        <p class="page-subtitle">Revise os itens selecionados e aplique cupons de desconto.</p>
      </div>

      <div class="two-col">
        <div class="card">
          <h2>Itens selecionados</h2>
          ${itemsHtml}
        </div>

        <aside class="card" aria-label="Resumo do carrinho">
          <h2>Resumo do Pedido</h2>
          <div class="summary-row">
            <span>Subtotal</span>
            <span id="cart-subtotal">${formatBRL(cart.subtotal)}</span>
          </div>
          <div class="summary-row">
            <span>Descontos</span>
            <span id="cart-discount">-${formatBRL(cart.discount_total)}</span>
          </div>
          <div class="summary-row summary-total">
            <span>Total</span>
            <strong id="cart-total" aria-label="Total do pedido">${formatBRL(cart.total)}</strong>
          </div>

          ${renderCouponSectionHtml(cart, couponFeedbackHtml)}

          <div class="actions-row">
            <a href="/checkout" data-route="/checkout" class="btn btn-primary">Ir para Checkout</a>
            <a href="/products" data-route="/products" class="btn btn-secondary">Continuar Comprando</a>
          </div>
        </aside>
      </div>
    </section>
  `;

  root.querySelectorAll(".btn-remove-item").forEach((button) => {
    button.addEventListener("click", async () => {
      const itemId = Number(button.getAttribute("data-item-id"));
      await apiRequest(`/api/cart/items/${itemId}`, { method: "DELETE" });
      await renderCart(root);
    });
  });

  bindCouponForm((_updatedCart, feedbackHtml) => {
    renderCart(root, feedbackHtml);
  });
}

/* ============================================================================
 * VIEW 3: PERFIL (/profile) — Bug 3 (Botão "Confirmar Endereço" sem handler)
 * ========================================================================== */
async function renderProfile(root) {
  const profile = await apiRequest("/api/profile");

  root.innerHTML = `
    <section aria-labelledby="profile-heading">
      <div class="page-header">
        <h1 id="profile-heading">Perfil do Usuário</h1>
        <p class="page-subtitle">Gerencie seus dados cadastrais e endereço de entrega.</p>
      </div>

      <div class="card" style="margin-bottom: 1.25rem;">
        <h2>Dados da Conta</h2>
        <p><strong>Nome:</strong> ${escapeHtml(profile.full_name)}</p>
        <p><strong>E-mail:</strong> ${escapeHtml(profile.email)}</p>
      </div>

      <div class="card">
        <h2>Endereço de Entrega</h2>
        <form id="address-form" aria-label="Formulário de endereço de entrega">
          <div class="form-grid">
            <div class="field">
              <label for="address-street">Rua</label>
              <input id="address-street" name="street" type="text" value="${escapeHtml(
                profile.street
              )}" />
            </div>

            <div class="field" style="max-width: 160px;">
              <label for="address-number">Número</label>
              <input id="address-number" name="number" type="text" value="${escapeHtml(
                profile.number
              )}" />
            </div>

            <div class="field">
              <label for="address-city">Cidade</label>
              <input id="address-city" name="city" type="text" value="${escapeHtml(
                profile.city
              )}" />
            </div>

            <div class="field" style="max-width: 120px;">
              <label for="address-state">Estado</label>
              <input id="address-state" name="state" type="text" maxlength="2" value="${escapeHtml(
                profile.state
              )}" />
            </div>

            <div class="field" style="max-width: 180px;">
              <label for="address-zip">CEP</label>
              <input id="address-zip" name="zip_code" type="text" value="${escapeHtml(
                profile.zip_code
              )}" />
            </div>
          </div>

          <!-- SEEDED BUG 3 (UI/Evento): botão renderiza normalmente mas não possui
               handler de clique nem dispara requisição/feedback ao ser clicado. -->
          <button type="button" id="confirm-address-btn" class="btn btn-primary">
            Confirmar Endereço
          </button>
        </form>
      </div>
    </section>
  `;
}

/* ============================================================================
 * VIEW 4: CHECKOUT (/checkout) — Cupom DESC10 + Cenário 5 (Pix saudável)
 * ========================================================================== */
async function renderCheckout(root, couponFeedbackHtml = "") {
  const cart = await apiRequest("/api/cart");
  updateCartBadge(cart);

  if (appState.lastOrder && !cart.items.length) {
    const order = appState.lastOrder;
    const methodLabel =
      {
        pix: "Pix",
        credit_card: "Cartão de Crédito",
        boleto: "Boleto Bancário",
      }[order.payment_method] || order.payment_method;

    root.innerHTML = `
      <section aria-labelledby="checkout-heading">
        <div class="page-header">
          <h1 id="checkout-heading">Checkout</h1>
        </div>

        <div id="order-confirmation" role="status" class="card alert-success">
          <h2>Pedido #${order.id} confirmado com sucesso!</h2>
          <p><strong>Forma de pagamento:</strong> ${escapeHtml(methodLabel)}</p>
          <p><strong>Total pago:</strong> ${formatBRL(order.total)}</p>
          ${
            order.pix_code
              ? `
            <div aria-label="Dados de pagamento via Pix">
              <h3>Código Pix Copia e Cola</h3>
              <div id="pix-code" class="pix-code-box">${escapeHtml(order.pix_code)}</div>
              <button type="button" id="copy-pix-btn" class="btn btn-secondary">
                Copiar código Pix
              </button>
              <span id="copy-pix-status" role="status" aria-live="polite"></span>
            </div>
          `
              : ""
          }
          <div class="actions-row">
            <a href="/products" data-route="/products" class="btn btn-primary">Voltar ao Catálogo</a>
          </div>
        </div>
      </section>
    `;

    const copyBtn = document.getElementById("copy-pix-btn");
    const copyStatus = document.getElementById("copy-pix-status");
    if (copyBtn && order.pix_code) {
      copyBtn.addEventListener("click", async () => {
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(order.pix_code);
          }
          copyStatus.textContent = "Código Pix copiado!";
        } catch (_err) {
          copyStatus.textContent = "Código Pix pronto para cópia manual.";
        }
      });
    }
    return;
  }

  if (!cart.items.length) {
    root.innerHTML = `
      <section aria-labelledby="checkout-heading">
        <div class="page-header">
          <h1 id="checkout-heading">Checkout</h1>
          <p class="page-subtitle">Seu carrinho está vazio. Adicione produtos antes de finalizar.</p>
        </div>
        <div class="card">
          <a href="/products" data-route="/products" class="btn btn-primary">Ir para o Catálogo</a>
        </div>
      </section>
    `;
    return;
  }

  root.innerHTML = `
    <section aria-labelledby="checkout-heading">
      <div class="page-header">
        <h1 id="checkout-heading">Checkout</h1>
        <p class="page-subtitle">Escolha a forma de pagamento e finalize seu pedido.</p>
      </div>

      <div class="two-col">
        <div class="card">
          <h2>Pagamento</h2>
          <form id="checkout-form" aria-label="Formulário de pagamento">
            <fieldset class="payment-fieldset">
              <legend>Forma de Pagamento</legend>

              <label class="payment-option">
                <input type="radio" name="payment_method" value="pix" checked />
                <span><strong>Pix</strong> — Pagamento instantâneo com aprovação imediata</span>
              </label>

              <label class="payment-option">
                <input type="radio" name="payment_method" value="credit_card" />
                <span><strong>Cartão de Crédito</strong> — Até 12x sem juros</span>
              </label>

              <label class="payment-option">
                <input type="radio" name="payment_method" value="boleto" />
                <span><strong>Boleto Bancário</strong> — Compensação em até 2 dias úteis</span>
              </label>
            </fieldset>

            <div id="checkout-feedback" aria-live="polite"></div>

            <button type="submit" id="pay-button" class="btn btn-primary">
              Pagar com Pix
            </button>
          </form>
        </div>

        <aside class="card" aria-label="Resumo do pedido no checkout">
          <h2>Resumo do Pedido</h2>
          <ul class="cart-list" aria-label="Itens do pedido">
            ${cart.items
              .map(
                (item) => `
              <li class="cart-item">
                <span>${item.quantity}× ${escapeHtml(item.name)}</span>
                <span>${formatBRL(item.line_total)}</span>
              </li>
            `
              )
              .join("")}
          </ul>

          <div class="summary-row" style="margin-top: 0.75rem;">
            <span>Subtotal</span>
            <span id="checkout-subtotal">${formatBRL(cart.subtotal)}</span>
          </div>
          <div class="summary-row">
            <span>Descontos</span>
            <span id="checkout-discount">-${formatBRL(cart.discount_total)}</span>
          </div>
          <div class="summary-row summary-total">
            <span>Total</span>
            <strong id="checkout-total" aria-label="Total do pedido">${formatBRL(
              cart.total
            )}</strong>
          </div>

          ${renderCouponSectionHtml(cart, couponFeedbackHtml)}
        </aside>
      </div>
    </section>
  `;

  bindCouponForm((_updatedCart, feedbackHtml) => {
    renderCheckout(root, feedbackHtml);
  });

  const checkoutForm = document.getElementById("checkout-form");
  const payButton = document.getElementById("pay-button");
  const checkoutFeedback = document.getElementById("checkout-feedback");

  const buttonLabels = {
    pix: "Pagar com Pix",
    credit_card: "Pagar com Cartão de Crédito",
    boleto: "Gerar Boleto e Finalizar",
  };

  checkoutForm.querySelectorAll('input[name="payment_method"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      payButton.textContent = buttonLabels[radio.value] || "Finalizar Pedido";
    });
  });

  checkoutForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const selected = checkoutForm.querySelector('input[name="payment_method"]:checked');
    const paymentMethod = selected ? selected.value : "pix";
    checkoutFeedback.innerHTML = "";

    try {
      const order = await apiRequest("/api/checkout", {
        method: "POST",
        body: JSON.stringify({ payment_method: paymentMethod }),
      });
      appState.lastOrder = order;
      await refreshCartBadge();
      announce(`Pedido ${order.id} confirmado com sucesso.`);
      await renderCheckout(root);
    } catch (err) {
      checkoutFeedback.innerHTML = `
        <div role="alert" class="alert alert-error">${escapeHtml(err.message)}</div>
      `;
    }
  });
}

/* ============================================================================
 * ROTEADOR PRINCIPAL
 * ========================================================================== */
async function renderRoute(route) {
  const normalized = getNormalizedRoute(route);
  updateNavState(normalized);

  const root = document.getElementById("app-content");
  if (!root) {
    return;
  }

  try {
    if (normalized === "/products") {
      await renderCatalog(root);
    } else if (normalized === "/cart") {
      await renderCart(root);
    } else if (normalized === "/profile") {
      await renderProfile(root);
    } else if (normalized === "/checkout") {
      await renderCheckout(root);
    }
  } catch (err) {
    console.error("Erro ao carregar tela:", err);
    root.innerHTML = `
      <div role="alert" class="alert alert-error">
        Não foi possível carregar os dados da aplicação (${escapeHtml(err.message)}).
        Verifique se o back-end está ativo em ${escapeHtml(API_BASE)}.
      </div>
    `;
  }
}

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-route]");
  if (!link) {
    return;
  }
  event.preventDefault();
  appState.lastOrder = null;
  navigateTo(link.getAttribute("data-route"));
});

window.addEventListener("popstate", () => {
  renderRoute(window.location.pathname);
});

document.addEventListener("DOMContentLoaded", async () => {
  await refreshCartBadge();
  await renderRoute(window.location.pathname);
});
