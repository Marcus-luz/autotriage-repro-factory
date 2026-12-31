const DEFAULT_POLL_INTERVAL_MS = 1500;

function resolvePollIntervalMs() {
  const params = new URLSearchParams(window.location.search);
  const fromQuery = Number(params.get("poll_ms"));
  if (Number.isFinite(fromQuery) && fromQuery >= 100 && fromQuery <= 10000) {
    return fromQuery;
  }
  const fromGlobal = Number(window.__FACTORY_POLL_INTERVAL_MS);
  if (Number.isFinite(fromGlobal) && fromGlobal >= 100 && fromGlobal <= 10000) {
    return fromGlobal;
  }
  return DEFAULT_POLL_INTERVAL_MS;
}

const state = {
  presets: [],
  selectedPresetId: null,
  activeReportId: null,
  pollTimerId: null,
  loadedArtifactKey: null,
  pollIntervalMs: resolvePollIntervalMs(),
};

const dom = {
  healthStatus: document.getElementById("health-status"),
  healthTargetUrl: document.getElementById("health-target-url"),
  healthQueueCounts: document.getElementById("health-queue-counts"),
  healthMaxAttempts: document.getElementById("health-max-attempts"),
  presetGrid: document.getElementById("preset-grid"),
  presetHint: document.getElementById("preset-behavior-hint"),
  reportForm: document.getElementById("report-form"),
  rawReportInput: document.getElementById("raw-report-input"),
  targetUrlInput: document.getElementById("target-url-input"),
  submitBtn: document.getElementById("submit-report-btn"),
  formFeedback: document.getElementById("form-feedback"),
  historyList: document.getElementById("history-list"),
  refreshHistoryBtn: document.getElementById("refresh-history-btn"),
  activeReportMeta: document.getElementById("active-report-meta"),
  currentStatusBadge: document.getElementById("current-status-badge"),
  stepper: document.getElementById("pipeline-stepper"),
  hardLimitBadge: document.getElementById("hard-limit-badge"),
  tokensInput: document.getElementById("tokens-input"),
  tokensOutput: document.getElementById("tokens-output"),
  tokensTotal: document.getElementById("tokens-total"),
  verdictCard: document.getElementById("verdict-card"),
  verdictTitle: document.getElementById("verdict-title"),
  verdictRoutePill: document.getElementById("verdict-route-pill"),
  verdictSeverityPill: document.getElementById("verdict-severity-pill"),
  verdictSummary: document.getElementById("verdict-summary"),
  verdictDetails: document.getElementById("verdict-details"),
  stageEventsList: document.getElementById("stage-events-list"),
  attemptsList: document.getElementById("attempts-list"),
  artifactCountTag: document.getElementById("artifact-count-tag"),
  artifactDownloads: document.getElementById("artifact-downloads"),
  screenshotContainer: document.getElementById("screenshot-container"),
  screenshotImg: document.getElementById("evidence-screenshot"),
  specFilenameLabel: document.getElementById("spec-filename-label"),
  codeTestSpec: document.getElementById("code-test-spec"),
  mdFilenameLabel: document.getElementById("md-filename-label"),
  codeReportMd: document.getElementById("code-report-md"),
};

function statusBadgeClass(status) {
  switch (status) {
    case "CONFIRMED":
      return "status-badge status-confirmed";
    case "DUPLICATE":
      return "status-badge status-duplicate";
    case "NEEDS_HUMAN_TRIAGE":
      return "status-badge status-escalate";
    case "FAILED":
      return "status-badge status-failed";
    case "QUEUED":
    case "TRIAGING":
    case "REPRODUCING":
    case "WRITING_TEST":
    case "JUDGING":
      return "status-badge status-running";
    default:
      return "status-badge status-neutral";
  }
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 1024) {
    return `${bytes || 0} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatTime(isoString) {
  if (!isoString) {
    return "—";
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return date.toLocaleTimeString("pt-BR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { Accept: "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errBody = await response.json();
      if (errBody && errBody.detail) {
        detail = typeof errBody.detail === "string" ? errBody.detail : JSON.stringify(errBody.detail);
      }
    } catch {
      // Keep fallback status string.
    }
    throw new Error(detail);
  }
  return response.json();
}

async function loadHealth() {
  try {
    const health = await fetchJson("/health");
    dom.healthStatus.textContent = "ONLINE";
    dom.healthStatus.className = "status-badge status-confirmed";
    dom.healthTargetUrl.textContent = health.target_app_url;
    dom.healthQueueCounts.textContent = `${health.queued_jobs} fila / ${health.active_jobs} ativo`;
    dom.healthMaxAttempts.textContent = `Hard Limit: ≤ ${health.max_repro_attempts}`;
  } catch {
    dom.healthStatus.textContent = "OFFLINE";
    dom.healthStatus.className = "status-badge status-failed";
  }
}

function renderPresets() {
  dom.presetGrid.textContent = "";
  for (const preset of state.presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "preset-card";
    btn.dataset.presetId = preset.id;
    btn.setAttribute("aria-pressed", String(state.selectedPresetId === preset.id));

    const top = document.createElement("div");
    top.className = "preset-card-top";

    const title = document.createElement("span");
    title.className = "preset-card-title";
    title.textContent = preset.title;

    const badge = document.createElement("span");
    badge.className = statusBadgeClass(preset.expected_status);
    badge.textContent = preset.expected_status;

    top.append(title, badge);

    const desc = document.createElement("span");
    desc.className = "preset-card-desc";
    desc.textContent = `${preset.target_route} — ${preset.short_description}`;

    btn.append(top, desc);
    btn.addEventListener("click", () => selectPreset(preset.id));
    dom.presetGrid.appendChild(btn);
  }
}

function selectPreset(presetId) {
  const preset = state.presets.find((item) => item.id === presetId);
  if (!preset) {
    return;
  }
  state.selectedPresetId = preset.id;
  dom.rawReportInput.value = preset.raw_report;
  dom.presetHint.hidden = false;
  dom.presetHint.textContent = `Comportamento esperado (${preset.expected_status}): ${preset.expected_behavior}`;
  dom.formFeedback.textContent = "";
  dom.formFeedback.classList.remove("is-error");

  for (const btn of dom.presetGrid.querySelectorAll(".preset-card")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.presetId === preset.id));
  }
}

async function loadPresets() {
  state.presets = await fetchJson("/api/v1/presets");
  renderPresets();
}

async function loadHistory() {
  const reports = await fetchJson("/api/v1/reports?limit=25");
  dom.historyList.textContent = "";

  if (!reports.length) {
    const empty = document.createElement("li");
    empty.className = "empty-placeholder";
    empty.textContent = "Nenhuma execução registrada ainda.";
    dom.historyList.appendChild(empty);
    return;
  }

  for (const item of reports) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "history-btn";
    btn.dataset.reportId = item.report_id;
    if (item.report_id === state.activeReportId) {
      btn.classList.add("is-selected");
    }

    const top = document.createElement("div");
    top.className = "history-top";

    const idSpan = document.createElement("span");
    idSpan.className = "history-id";
    idSpan.textContent = item.report_id;

    const statusSpan = document.createElement("span");
    statusSpan.className = statusBadgeClass(item.status);
    statusSpan.textContent = item.status;

    top.append(idSpan, statusSpan);

    const snippet = document.createElement("p");
    snippet.className = "history-snippet";
    snippet.textContent = item.raw_report;

    const meta = document.createElement("div");
    meta.className = "history-meta";
    const sevText = item.severity ? `sev=${item.severity}` : "sev=—";
    meta.textContent = `${sevText} · ${item.attempt_count}/${item.max_attempts} tent. · ${item.total_tokens} tok · ${formatTime(item.created_at)}`;

    btn.append(top, snippet, meta);
    btn.addEventListener("click", () => openReport(item.report_id));
    li.appendChild(btn);
    dom.historyList.appendChild(li);
  }
}

function computeStepStates(detail) {
  const ordered = ["triage", "repro", "test_writer", "qa_judge", "verdict"];
  const result = {
    triage: "pending",
    repro: "pending",
    test_writer: "pending",
    qa_judge: "pending",
    verdict: "pending",
  };

  if (!detail) {
    return result;
  }

  const status = detail.status;
  if (status === "QUEUED") {
    return result;
  }

  if (status === "DUPLICATE") {
    return {
      triage: "completed",
      repro: "skipped",
      test_writer: "skipped",
      qa_judge: "skipped",
      verdict: "completed",
    };
  }

  if (status === "CONFIRMED" || status === "NEEDS_HUMAN_TRIAGE") {
    return {
      triage: "completed",
      repro: "completed",
      test_writer: "completed",
      qa_judge: "completed",
      verdict: "completed",
    };
  }

  if (status === "FAILED") {
    const visited = new Set((detail.stage_history || []).map((ev) => ev.stage));
    for (const step of ordered) {
      if (step === "verdict") {
        result[step] = "failed";
      } else if (visited.has(step)) {
        result[step] = "completed";
      }
    }
    return result;
  }

  const activeStageMap = {
    TRIAGING: "triage",
    REPRODUCING: "repro",
    WRITING_TEST: "test_writer",
    JUDGING: "qa_judge",
  };
  const activeStep = activeStageMap[status] || detail.current_stage;
  let reachedActive = false;
  for (const step of ordered) {
    if (step === activeStep) {
      result[step] = "active";
      reachedActive = true;
    } else if (!reachedActive) {
      result[step] = "completed";
    } else {
      result[step] = "pending";
    }
  }
  return result;
}

function renderStepper(detail) {
  const stepStates = computeStepStates(detail);
  for (const item of dom.stepper.querySelectorAll(".step-item")) {
    const stepKey = item.dataset.step;
    item.dataset.stepState = stepStates[stepKey] || "pending";
  }
}

function renderVerdict(detail) {
  dom.verdictCard.dataset.verdictStatus = detail.status;
  dom.verdictDetails.textContent = "";
  dom.verdictDetails.hidden = true;

  if (detail.triage) {
    dom.verdictRoutePill.hidden = false;
    dom.verdictRoutePill.textContent = `rota: ${detail.triage.target_route}`;
    dom.verdictSeverityPill.hidden = false;
    dom.verdictSeverityPill.textContent = `severidade: ${detail.triage.severity}`;
  } else {
    dom.verdictRoutePill.hidden = true;
    dom.verdictSeverityPill.hidden = true;
  }

  if (detail.status === "CONFIRMED") {
    dom.verdictTitle.textContent = "Veredito: CONFIRMED — Bug Reproduzido com Prova E2E";
    dom.verdictSummary.textContent =
      (detail.qa_verdict && detail.qa_verdict.reason) ||
      "O Independent QA Judge auditou o teste falhando no sandbox e confirmou a reprodução determinística.";
  } else if (detail.status === "DUPLICATE") {
    const dupId = (detail.triage && detail.triage.duplicate_of_id) || "backlog";
    dom.verdictTitle.textContent = `Veredito: DUPLICATE — Early Exit (${dupId})`;
    dom.verdictSummary.textContent =
      (detail.triage && detail.triage.hypothesis) ||
      "Ticket identificado como duplicata existente no backlog sem abrir navegador (custo zero de browser).";
  } else if (detail.status === "NEEDS_HUMAN_TRIAGE") {
    dom.verdictTitle.textContent = "Veredito: NEEDS_HUMAN_TRIAGE — Escalado para Engenharia";
    dom.verdictSummary.textContent =
      (detail.qa_verdict && detail.qa_verdict.reason) ||
      `Limite determinístico de ${detail.attempt_count}/${detail.max_attempts} tentativas atingido sem confirmação segura.`;
  } else if (detail.status === "FAILED") {
    dom.verdictTitle.textContent = "Status: FAILED — Erro Operacional na Execução";
    dom.verdictSummary.textContent = detail.error || "A execução falhou antes de produzir um veredito.";
  } else {
    dom.verdictTitle.textContent = `Em execução: ${detail.status}`;
    const latestEvent =
      detail.stage_history && detail.stage_history.length
        ? detail.stage_history[detail.stage_history.length - 1].message
        : "Processando pipeline multiagente...";
    dom.verdictSummary.textContent = latestEvent;
  }

  if (detail.triage && detail.triage.hypothesis && detail.status !== "DUPLICATE") {
    dom.verdictDetails.hidden = false;
    dom.verdictDetails.textContent = `Hipótese da Triagem: ${detail.triage.hypothesis}`;
  }
}

function renderTimelines(detail) {
  dom.stageEventsList.textContent = "";
  const history = detail.stage_history || [];
  if (!history.length) {
    const li = document.createElement("li");
    li.className = "empty-placeholder";
    li.textContent = "Sem eventos registrados.";
    dom.stageEventsList.appendChild(li);
  } else {
    for (const ev of history) {
      const li = document.createElement("li");
      li.className = "event-item";
      const top = document.createElement("div");
      top.className = "event-item-top";
      const left = document.createElement("span");
      left.textContent = `${ev.status} (${ev.stage})`;
      const right = document.createElement("span");
      right.textContent = formatTime(ev.timestamp);
      top.append(left, right);

      const msg = document.createElement("div");
      msg.textContent = ev.message;
      li.append(top, msg);
      dom.stageEventsList.appendChild(li);
    }
  }

  dom.attemptsList.textContent = "";
  const attempts = detail.attempts || [];
  if (!attempts.length) {
    const li = document.createElement("li");
    li.className = "empty-placeholder";
    li.textContent =
      detail.status === "DUPLICATE"
        ? "Early Exit: navegador não foi aberto."
        : "Nenhuma tentativa de navegador registrada ainda.";
    dom.attemptsList.appendChild(li);
  } else {
    for (const att of attempts) {
      const li = document.createElement("li");
      li.className = "event-item";
      const top = document.createElement("div");
      top.className = "event-item-top";
      const left = document.createElement("span");
      left.textContent = `Tentativa #${att.attempt_number}`;
      const right = document.createElement("span");
      right.textContent = att.reproduced ? "reproduzido" : "não reproduzido";
      top.append(left, right);

      const body = document.createElement("div");
      body.textContent =
        att.observed_behavior ||
        `${att.steps_executed.length} passo(s), ${att.console_errors.length} erro(s) console, ${att.network_errors.length} erro(s) rede.`;
      li.append(top, body);
      dom.attemptsList.appendChild(li);
    }
  }
}

async function fetchTextArtifact(url) {
  const response = await fetch(url);
  if (!response.ok) {
    return `Falha ao carregar pré-visualização (HTTP ${response.status}).`;
  }
  return response.text();
}

async function renderEvidence(detail) {
  const artifacts = detail.artifacts || [];
  dom.artifactCountTag.textContent = `${artifacts.length} artefato(s)`;

  const artifactFingerprint = `${detail.report_id}:${artifacts.map((a) => `${a.name}:${a.size_bytes}`).join("|")}`;
  if (state.loadedArtifactKey === artifactFingerprint) {
    return;
  }
  state.loadedArtifactKey = artifactFingerprint;

  dom.artifactDownloads.textContent = "";
  if (!artifacts.length) {
    const empty = document.createElement("span");
    empty.className = "empty-inline";
    empty.textContent = "Nenhum artefato disponível para este relatório.";
    dom.artifactDownloads.appendChild(empty);
  } else {
    for (const art of artifacts) {
      const link = document.createElement("a");
      link.className = "artifact-link";
      link.href = art.url;
      link.download = art.name;
      link.dataset.artifactKind = art.kind;
      link.textContent = `${art.name} (${formatBytes(art.size_bytes)})`;
      dom.artifactDownloads.appendChild(link);
    }
  }

  const screenshotArt = artifacts.find((a) => a.kind === "screenshot");
  if (screenshotArt) {
    dom.screenshotImg.src = screenshotArt.url;
    dom.screenshotContainer.hidden = false;
  } else {
    dom.screenshotImg.removeAttribute("src");
    dom.screenshotContainer.hidden = true;
  }

  const specArt = artifacts.find((a) => a.kind === "test_spec");
  if (specArt) {
    dom.specFilenameLabel.textContent = specArt.name;
    dom.codeTestSpec.textContent = await fetchTextArtifact(specArt.url);
  } else {
    dom.specFilenameLabel.textContent = "—";
    dom.codeTestSpec.textContent = "Nenhum arquivo .py gerado para esta execução.";
  }

  const mdArt = artifacts.find((a) => a.kind === "report_md");
  if (mdArt) {
    dom.mdFilenameLabel.textContent = mdArt.name;
    dom.codeReportMd.textContent = await fetchTextArtifact(mdArt.url);
  } else {
    dom.mdFilenameLabel.textContent = "—";
    dom.codeReportMd.textContent = "Nenhum relatório .md publicado ainda.";
  }
}

async function renderReportDetail(detail) {
  dom.activeReportMeta.textContent = `${detail.report_id} · alvo: ${detail.target_url}`;
  dom.currentStatusBadge.textContent = detail.status;
  dom.currentStatusBadge.className = statusBadgeClass(detail.status);

  dom.hardLimitBadge.textContent = `${detail.attempt_count} / ${detail.max_attempts}`;
  dom.hardLimitBadge.classList.toggle(
    "limit-reached",
    detail.attempt_count >= detail.max_attempts
  );

  const tokens = detail.token_usage || {
    input_tokens: 0,
    output_tokens: 0,
    total_tokens: 0,
    llm_calls: 0,
  };
  dom.tokensInput.textContent = String(tokens.input_tokens);
  dom.tokensOutput.textContent = String(tokens.output_tokens);
  dom.tokensTotal.textContent = `${tokens.total_tokens} (${tokens.llm_calls})`;

  renderStepper(detail);
  renderVerdict(detail);
  renderTimelines(detail);
  await renderEvidence(detail);
}

function stopPolling() {
  if (state.pollTimerId !== null) {
    window.clearInterval(state.pollTimerId);
    state.pollTimerId = null;
  }
}

async function pollActiveReport() {
  const reportId = state.activeReportId;
  if (!reportId) {
    stopPolling();
    return;
  }
  try {
    const detail = await fetchJson(`/api/v1/reports/${encodeURIComponent(reportId)}`);
    if (state.activeReportId !== reportId) {
      return;
    }
    await renderReportDetail(detail);
    if (detail.is_terminal) {
      stopPolling();
      await Promise.all([loadHistory(), loadHealth()]);
    }
  } catch (err) {
    stopPolling();
    dom.formFeedback.textContent = `Erro ao consultar relatório: ${err.message}`;
    dom.formFeedback.classList.add("is-error");
  }
}

async function openReport(reportId) {
  stopPolling();
  state.activeReportId = reportId;
  state.loadedArtifactKey = null;

  for (const btn of dom.historyList.querySelectorAll(".history-btn")) {
    btn.classList.toggle("is-selected", btn.dataset.reportId === reportId);
  }

  await pollActiveReport();
  if (state.activeReportId === reportId) {
    const currentStatus = dom.currentStatusBadge.textContent;
    const isTerminal = ["CONFIRMED", "DUPLICATE", "NEEDS_HUMAN_TRIAGE", "FAILED"].includes(
      currentStatus
    );
    if (!isTerminal && state.pollTimerId === null) {
      state.pollTimerId = window.setInterval(() => {
        void pollActiveReport();
      }, state.pollIntervalMs);
    }
  }
}

async function handleFormSubmit(event) {
  event.preventDefault();
  const rawReport = dom.rawReportInput.value.trim();
  const targetUrl = dom.targetUrlInput.value.trim();

  if (!rawReport) {
    dom.formFeedback.textContent = "Informe um relato de bug ou selecione um preset acima.";
    dom.formFeedback.classList.add("is-error");
    return;
  }

  dom.submitBtn.disabled = true;
  dom.formFeedback.classList.remove("is-error");
  dom.formFeedback.textContent = "Enviando relato para a fila da fábrica...";

  try {
    const created = await fetchJson("/api/v1/reports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_report: rawReport,
        target_url: targetUrl || null,
      }),
    });

    dom.formFeedback.textContent = `Relato enfileirado (${created.report_id} · HTTP 202 ${created.status}).`;
    await Promise.all([loadHistory(), loadHealth()]);
    await openReport(created.report_id);
  } catch (err) {
    dom.formFeedback.textContent = `Falha ao enviar relato: ${err.message}`;
    dom.formFeedback.classList.add("is-error");
  } finally {
    dom.submitBtn.disabled = false;
  }
}

async function bootstrap() {
  dom.reportForm.addEventListener("submit", (event) => {
    void handleFormSubmit(event);
  });
  dom.refreshHistoryBtn.addEventListener("click", () => {
    void Promise.all([loadHistory(), loadHealth()]);
  });

  await Promise.all([loadHealth(), loadPresets(), loadHistory()]);
}

void bootstrap();
