import hljs from "highlight.js/lib/core";
import jsonLang from "highlight.js/lib/languages/json";
import pythonLang from "highlight.js/lib/languages/python";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Clock,
  Copy,
  Download,
  FileArchive,
  FileCode2,
  FileJson,
  FileText,
  Film,
  Image as ImageIcon,
  Loader2,
  Minus,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Link, useParams } from "react-router-dom";
import remarkGfm from "remark-gfm";
import { SeverityBadge, StatusBadge } from "@/components/app/StatusBadge";
import { useTenant } from "@/components/tenant-provider";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ApiError,
  type ArtifactInfo,
  downloadArtifactFile,
  getReportDetail,
  type ReportDetailResponse,
  type ReportStage,
} from "@/lib/api";
import {
  formatBytes,
  formatDateTime,
  formatTokens,
  normalizeUiCopy,
} from "@/lib/format";
import { useArtifactObjectUrl, useArtifactText } from "@/lib/use-artifact";
import { cn } from "@/lib/utils";

hljs.registerLanguage("python", pythonLang);
hljs.registerLanguage("json", jsonLang);

type StepVisualState = "completed" | "active" | "skipped" | "failed" | "upcoming";

interface StepperDefinition {
  key: Exclude<ReportStage, "queued">;
  label: string;
}

const STEPPER_STAGES: ReadonlyArray<StepperDefinition> = [
  { key: "triage", label: "Triagem" },
  { key: "repro", label: "Reprodução" },
  { key: "test_writer", label: "Test Writer" },
  { key: "qa_judge", label: "QA Judge" },
  { key: "verdict", label: "Veredito" },
];

const STAGE_ORDER: Record<ReportStage, number> = {
  queued: 0,
  triage: 1,
  repro: 2,
  test_writer: 3,
  qa_judge: 4,
  verdict: 5,
};

function computeStepperStates(
  detail: ReportDetailResponse,
): Record<Exclude<ReportStage, "queued">, { state: StepVisualState; caption: string }> {
  if (detail.status === "DUPLICATE") {
    return {
      triage: { state: "completed", caption: "Duplicata detectada" },
      repro: { state: "skipped", caption: "Early Exit (0 browser)" },
      test_writer: { state: "skipped", caption: "Early Exit" },
      qa_judge: { state: "skipped", caption: "Early Exit" },
      verdict: { state: "completed", caption: "DUPLICATE" },
    };
  }

  if (detail.status === "CONFIRMED" || detail.status === "NEEDS_HUMAN_TRIAGE") {
    return {
      triage: { state: "completed", caption: "Concluído" },
      repro: { state: "completed", caption: `${detail.attempt_count} tentativa(s)` },
      test_writer: { state: "completed", caption: "Spec executado" },
      qa_judge: { state: "completed", caption: detail.qa_verdict?.decision ?? "Auditado" },
      verdict: { state: "completed", caption: detail.status },
    };
  }

  if (detail.status === "FAILED") {
    const reachedStages = new Set(detail.stage_history.map((ev) => ev.stage));
    return {
      triage: {
        state: reachedStages.has("triage") ? "completed" : "upcoming",
        caption: reachedStages.has("triage") ? "Executado" : "Não iniciado",
      },
      repro: {
        state: reachedStages.has("repro") ? "completed" : "upcoming",
        caption: reachedStages.has("repro") ? "Executado" : "Não iniciado",
      },
      test_writer: {
        state: reachedStages.has("test_writer") ? "completed" : "upcoming",
        caption: reachedStages.has("test_writer") ? "Executado" : "Não iniciado",
      },
      qa_judge: {
        state: reachedStages.has("qa_judge") ? "completed" : "upcoming",
        caption: reachedStages.has("qa_judge") ? "Executado" : "Não iniciado",
      },
      verdict: { state: "failed", caption: "Falha registrada" },
    };
  }

  // Non-terminal active/queued run
  const currentIdx = STAGE_ORDER[detail.current_stage] ?? 0;
  const result = {} as Record<
    Exclude<ReportStage, "queued">,
    { state: StepVisualState; caption: string }
  >;

  for (const step of STEPPER_STAGES) {
    const stepIdx = STAGE_ORDER[step.key];
    if (currentIdx === 0 && step.key === "triage") {
      result[step.key] = { state: "active", caption: "Na fila" };
    } else if (stepIdx < currentIdx) {
      result[step.key] = { state: "completed", caption: "Concluído" };
    } else if (stepIdx === currentIdx) {
      result[step.key] = { state: "active", caption: "Em execução" };
    } else {
      result[step.key] = { state: "upcoming", caption: "Aguardando" };
    }
  }
  return result;
}

function resolveNodeVisuals(
  state: StepVisualState,
  stageKey: Exclude<ReportStage, "queued">,
  reportStatus: ReportDetailResponse["status"],
): {
  circleClass: string;
  labelClass: string;
  icon: "check" | "loader" | "minus" | "x" | "number";
} {
  if (state === "completed") {
    if (stageKey === "verdict") {
      if (reportStatus === "CONFIRMED") {
        return {
          circleClass: "bg-[#10B981] text-white ring-4 ring-[#10B981]/15 shadow-xs",
          labelClass: "text-emerald-700 dark:text-emerald-400",
          icon: "check",
        };
      }
      if (reportStatus === "DUPLICATE") {
        return {
          circleClass: "bg-[#0284C7] text-white ring-4 ring-[#0284C7]/15 shadow-xs",
          labelClass: "text-[#0369A1] dark:text-[#38BDF8]",
          icon: "check",
        };
      }
      if (reportStatus === "NEEDS_HUMAN_TRIAGE") {
        return {
          circleClass: "bg-[#F59E0B] text-white ring-4 ring-[#F59E0B]/15 shadow-xs",
          labelClass: "text-amber-700 dark:text-amber-400",
          icon: "check",
        };
      }
    }
    return {
      circleClass: "bg-[#0D9488] text-white shadow-xs",
      labelClass: "text-ink",
      icon: "check",
    };
  }

  if (state === "active") {
    return {
      circleClass:
        "bg-[#0D9488] text-white ring-4 ring-[#0D9488]/25 shadow-[0_0_0_1px_rgba(13,148,136,0.35)]",
      labelClass: "text-[#0D9488] dark:text-[#2DD4BF]",
      icon: "loader",
    };
  }

  if (state === "skipped") {
    return {
      circleClass:
        "border-2 border-[#0284C7] bg-surface text-[#0284C7] dark:border-[#38BDF8] dark:text-[#38BDF8]",
      labelClass: "text-[#0369A1] dark:text-[#38BDF8]",
      icon: "minus",
    };
  }

  if (state === "failed") {
    return {
      circleClass: "bg-[#EF4444] text-white ring-4 ring-[#EF4444]/15 shadow-xs",
      labelClass: "text-red-700 dark:text-red-400",
      icon: "x",
    };
  }

  return {
    circleClass: "border-2 border-hairline bg-surface text-ink-muted",
    labelClass: "text-ink-muted",
    icon: "number",
  };
}

function resolveConnectorClass(prevState: StepVisualState, nextState: StepVisualState): string {
  if (prevState === "skipped" || nextState === "skipped") {
    return "border-t-2 border-dashed border-[#0284C7]/50 bg-transparent h-0";
  }
  if (nextState === "failed") {
    return "h-[2px] bg-[#EF4444]/70";
  }
  if (prevState === "completed" && (nextState === "completed" || nextState === "active")) {
    return "h-[2px] bg-[#0D9488]";
  }
  return "h-[2px] bg-hairline";
}

export function InvestigationRoomPage() {
  const { id: reportId } = useParams<{ id: string }>();
  const { tenantId, activeWorkspace, refreshWorkspaces } = useTenant();

  const [detail, setDetail] = useState<ReportDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("summary");

  const [copiedId, setCopiedId] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [downloadingName, setDownloadingName] = useState<string | null>(null);

  const refreshedTerminalRef = useRef<string | null>(null);

  // Poll every 1.5s strictly while is_terminal === false, stopping immediately on terminal/404/unmount.
  useEffect(() => {
    if (!reportId) return;

    let active = true;
    let timerId: number | undefined;
    let currentController: AbortController | null = null;

    setDetail(null);
    setLoading(true);
    setNotFound(false);
    setError(null);

    async function pollReport() {
      if (!reportId) return;
      currentController?.abort();
      const controller = new AbortController();
      currentController = controller;

      try {
        const payload = await getReportDetail(reportId, tenantId, controller.signal);
        if (!active || controller.signal.aborted) return;

        setDetail(payload);
        setNotFound(false);
        setError(null);
        setLoading(false);

        if (!payload.is_terminal) {
          timerId = window.setTimeout(() => {
            void pollReport();
          }, 1500);
        } else if (refreshedTerminalRef.current !== `${tenantId}:${payload.report_id}`) {
          refreshedTerminalRef.current = `${tenantId}:${payload.report_id}`;
          void refreshWorkspaces();
        }
      } catch (err: unknown) {
        if (!active || controller.signal.aborted) return;
        setLoading(false);
        if (err instanceof ApiError && err.status === 404) {
          setDetail(null);
          setNotFound(true);
          setError(null);
          return;
        }
        setError(err instanceof Error ? err.message : "Falha ao consultar a investigação.");
      }
    }

    void pollReport();

    return () => {
      active = false;
      currentController?.abort();
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
    };
  }, [reportId, tenantId, refreshWorkspaces]);

  const artifactByKind = useMemo(() => {
    const map: Partial<Record<ArtifactInfo["kind"], ArtifactInfo>> = {};
    for (const art of detail?.artifacts ?? []) {
      map[art.kind] = art;
    }
    return map;
  }, [detail?.artifacts]);

  const specArt = artifactByKind.test_spec ?? null;
  const screenshotArt = artifactByKind.screenshot ?? null;
  const videoArt = artifactByKind.video ?? null;
  const traceArt = artifactByKind.trace ?? null;
  const reportJsonArt = artifactByKind.report_json ?? null;
  const reportMdArt = artifactByKind.report_md ?? null;

  // Authenticated artifact fetches using X-Tenant-ID and automatic ObjectURL cleanup.
  const specTextState = useArtifactText(
    specArt?.url ?? null,
    tenantId,
    Boolean(specArt) && (activeTab === "code" || detail?.is_terminal === true),
  );
  const markdownTextState = useArtifactText(
    reportMdArt?.url ?? null,
    tenantId,
    Boolean(reportMdArt) && (activeTab === "markdown" || detail?.is_terminal === true),
  );
  const screenshotBlobState = useArtifactObjectUrl(
    screenshotArt?.url ?? null,
    tenantId,
    Boolean(screenshotArt),
  );
  const videoBlobState = useArtifactObjectUrl(
    videoArt?.url ?? null,
    tenantId,
    Boolean(videoArt) && activeTab === "evidence",
  );

  const highlightedSpec = useMemo(() => {
    if (!specTextState.content) return null;
    const normalized = specTextState.content.replace(/\r\n/g, "\n").replace(/\n$/, "");
    const linesCount = normalized.split("\n").length;
    const html = hljs.highlight(normalized, { language: "python" }).value;
    return { raw: specTextState.content, html, linesCount };
  }, [specTextState.content]);

  async function handleCopyText(text: string, kind: "id" | "code") {
    try {
      await navigator.clipboard.writeText(text);
      if (kind === "id") {
        setCopiedId(true);
        window.setTimeout(() => setCopiedId(false), 1800);
      } else {
        setCopiedCode(true);
        window.setTimeout(() => setCopiedCode(false), 1800);
      }
    } catch {
      // Ignore clipboard permission denial in headless environments.
    }
  }

  async function handleDownload(art: ArtifactInfo) {
    setDownloadingName(art.name);
    try {
      await downloadArtifactFile(art.url, art.name, tenantId);
    } finally {
      setDownloadingName(null);
    }
  }

  if (loading && !detail) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6 lg:px-8">
        <Card>
          <CardContent className="flex items-center justify-center gap-2.5 py-16 text-sm text-ink-secondary">
            <Loader2 className="h-4 w-4 animate-spin text-[#0D9488]" />
            Carregando sala de investigação...
          </CardContent>
        </Card>
      </div>
    );
  }

  if (notFound) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-14 sm:px-6">
        <Card data-testid="run-not-found-card">
          <CardContent className="flex flex-col items-center justify-center px-6 py-14 text-center">
            <span className="inline-flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-surface-muted text-amber-600 dark:text-amber-400">
              <ShieldAlert className="h-5 w-5" />
            </span>
            <h1 className="mt-4 text-lg font-semibold text-ink">
              Investigação não encontrada neste workspace
            </h1>
            <p className="mt-2 max-w-md text-sm leading-relaxed text-ink-secondary">
              O relatório <code className="text-ink">{reportId}</code> não existe ou pertence a
              outro workspace isolado. O workspace ativo atual é{" "}
              <strong className="font-medium text-ink">{activeWorkspace.name}</strong> (
              <code>{tenantId}</code>).
            </p>
            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <Link to="/app" className={buttonVariants({ variant: "default" })}>
                <ArrowLeft className="h-4 w-4" />
                Voltar para Overview
              </Link>
              <Link to="/app/new" className={buttonVariants({ variant: "outline" })}>
                Nova Investigação
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-14 sm:px-6">
        <Card className="border-red-500/30">
          <CardContent className="flex flex-col items-center py-12 text-center">
            <p className="text-sm font-medium text-red-700 dark:text-red-300">
              {error ?? "Não foi possível carregar os dados desta investigação."}
            </p>
            <Link to="/app" className={cn(buttonVariants({ variant: "outline" }), "mt-4")}>
              Voltar para Overview
            </Link>
          </CardContent>
        </Card>
      </div>
    );
  }

  const stepperStates = computeStepperStates(detail);
  const latestEvent =
    detail.stage_history.length > 0
      ? detail.stage_history[detail.stage_history.length - 1]
      : null;

  return (
    <div className="mx-auto max-w-6xl px-4 py-7 sm:px-6 lg:px-8">
      {/* Decision Header */}
      <div className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/app"
              className="inline-flex items-center gap-1 text-xs font-medium text-ink-secondary transition-colors hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Overview
            </Link>
            <span className="text-ink-muted">/</span>
            <Badge variant="outline" className="font-mono text-[10.5px]">
              {activeWorkspace.name} · {detail.tenant_id}
            </Badge>
          </div>

          <div className="flex items-center gap-2">
            {!detail.is_terminal && (
              <Badge variant="brand" className="font-mono text-[10.5px]">
                <Loader2 className="h-3 w-3 animate-spin" />
                Polling 1.5s ativo
              </Badge>
            )}
            <StatusBadge status={detail.status} />
          </div>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-2.5 min-w-0">
            <h1 className="truncate font-mono text-xl font-semibold tracking-tight text-ink sm:text-2xl">
              {detail.report_id}
            </h1>
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2.5 text-xs"
              onClick={() => void handleCopyText(detail.report_id, "id")}
            >
              {copiedId ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedId ? "Copiado" : "Copiar ID"}
            </Button>
          </div>

          <span className="font-mono text-xs text-ink-muted">
            Criado em {formatDateTime(detail.created_at)}
          </span>
        </div>

        {/* 4 Telemetry Decision Strips */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Card>
            <CardContent className="px-4 py-3.5 pt-3.5">
              <span className="block text-[11px] font-medium text-ink-muted">Hard Limit</span>
              <span
                data-testid="decision-hard-limit"
                className="mt-1 block font-mono text-base font-semibold text-ink tabular-nums"
              >
                {detail.attempt_count} / {detail.max_attempts}
              </span>
              <span className="text-[11px] text-ink-secondary">tentativas no sandbox</span>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="px-4 py-3.5 pt-3.5">
              <span className="block text-[11px] font-medium text-ink-muted">
                Severidade e Rota
              </span>
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                {detail.triage ? (
                  <>
                    <SeverityBadge severity={detail.triage.severity} />
                    <span className="font-mono text-xs font-medium text-ink">
                      {detail.triage.target_route}
                    </span>
                  </>
                ) : (
                  <span className="font-mono text-xs text-ink-secondary">Aguardando triagem</span>
                )}
              </div>
              <span className="mt-0.5 block truncate font-mono text-[10.5px] text-ink-muted">
                {detail.target_url}
              </span>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="px-4 py-3.5 pt-3.5">
              <span className="block text-[11px] font-medium text-ink-muted">Saída do Runner</span>
              <span className="mt-1 block font-mono text-base font-semibold text-ink tabular-nums">
                {detail.test_exit_code !== null
                  ? `exit_code=${detail.test_exit_code}`
                  : detail.status === "DUPLICATE"
                    ? "Early Exit"
                    : "Pendente"}
              </span>
              <span className="text-[11px] text-ink-secondary">
                {detail.artifacts.length} artefato(s) verificado(s)
              </span>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="px-4 py-3.5 pt-3.5">
              <span className="block text-[11px] font-medium text-ink-muted">
                Consumo de Tokens
              </span>
              <span className="mt-1 block font-mono text-base font-semibold text-ink tabular-nums">
                {formatTokens(detail.token_usage.total_tokens)}
              </span>
              <span className="font-mono text-[10.5px] text-ink-secondary tabular-nums">
                In {formatTokens(detail.token_usage.input_tokens)} · Out{" "}
                {formatTokens(detail.token_usage.output_tokens)}
              </span>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Real-Time Technical Connected-Node Pipeline Stepper */}
      <Card className="mt-5">
        <CardContent className="px-5 py-5 pt-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono text-[10.5px] font-semibold uppercase tracking-wider text-ink-muted">
              Pipeline de Reprodução
            </span>
            <span className="font-mono text-[11px] text-ink-secondary tabular-nums">
              {detail.status === "DUPLICATE"
                ? "Early Exit · 0 sessões de navegador"
                : `${detail.attempt_count}/${detail.max_attempts} tentativa(s) no sandbox`}
            </span>
          </div>

          <ol
            aria-label="Progresso das etapas da investigação"
            className="grid grid-cols-1 gap-4 sm:grid-cols-5 sm:gap-0"
          >
            {STEPPER_STAGES.map((step, index) => {
              const info = stepperStates[step.key];
              const prevInfo = index > 0 ? stepperStates[STEPPER_STAGES[index - 1].key] : null;
              const nextInfo =
                index < STEPPER_STAGES.length - 1
                  ? stepperStates[STEPPER_STAGES[index + 1].key]
                  : null;
              const visuals = resolveNodeVisuals(info.state, step.key, detail.status);

              return (
                <li
                  key={step.key}
                  data-testid={`stepper-stage-${step.key}`}
                  data-stage-state={info.state}
                  className="relative flex items-start gap-3 sm:flex-col sm:items-center sm:gap-0 sm:px-2 sm:text-center"
                >
                  {/* Desktop Left Connecting Rail */}
                  {prevInfo && (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "pointer-events-none absolute right-1/2 top-4 hidden w-1/2 -translate-y-1/2 sm:block",
                        resolveConnectorClass(prevInfo.state, info.state),
                      )}
                    />
                  )}

                  {/* Desktop Right Connecting Rail */}
                  {nextInfo && (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "pointer-events-none absolute left-1/2 top-4 hidden w-1/2 -translate-y-1/2 sm:block",
                        resolveConnectorClass(info.state, nextInfo.state),
                      )}
                    />
                  )}

                  {/* Mobile Vertical Connecting Rail */}
                  {nextInfo && (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "pointer-events-none absolute left-[15px] top-8 -bottom-4 w-[2px] sm:hidden",
                        info.state === "completed" &&
                          (nextInfo.state === "completed" || nextInfo.state === "active")
                          ? "bg-[#0D9488]"
                          : info.state === "skipped" || nextInfo.state === "skipped"
                            ? "w-0 border-l-2 border-dashed border-[#0284C7]/50 bg-transparent"
                            : "bg-hairline",
                      )}
                    />
                  )}

                  {/* Circular Filled Node */}
                  <span
                    className={cn(
                      "relative z-10 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-all",
                      visuals.circleClass,
                    )}
                  >
                    {visuals.icon === "check" && <Check className="h-4 w-4 stroke-[2.5]" />}
                    {visuals.icon === "loader" && <Loader2 className="h-4 w-4 animate-spin" />}
                    {visuals.icon === "minus" && <Minus className="h-3.5 w-3.5 stroke-[2.5]" />}
                    {visuals.icon === "x" && <X className="h-4 w-4 stroke-[2.5]" />}
                    {visuals.icon === "number" && (
                      <span className="font-mono text-xs font-semibold tabular-nums">
                        {index + 1}
                      </span>
                    )}
                  </span>

                  {/* Clean Labels Below Node (Desktop) / Right of Node (Mobile) */}
                  <div className="min-w-0 pt-0.5 sm:mt-2.5 sm:pt-0">
                    <p className={cn("truncate text-xs font-semibold", visuals.labelClass)}>
                      {step.label}
                    </p>
                    <p className="mt-0.5 truncate font-mono text-[10.5px] text-ink-secondary">
                      {info.caption}
                    </p>
                  </div>
                </li>
              );
            })}
          </ol>
        </CardContent>
      </Card>

      {/* Organized Investigation Tabs */}
      <div className="mt-6">
        <Tabs value={activeTab} onValueChange={setActiveTab} defaultValue="summary">
          <div className="overflow-x-auto pb-1">
            <TabsList aria-label="Dossiê da investigação" className="w-max min-w-full sm:w-auto">
              <TabsTrigger value="summary">
                <ShieldCheck className="h-3.5 w-3.5" />
                Resumo e Veredito
              </TabsTrigger>
              <TabsTrigger value="code">
                <FileCode2 className="h-3.5 w-3.5" />
                Código de Teste (.py)
              </TabsTrigger>
              <TabsTrigger value="evidence">
                <ImageIcon className="h-3.5 w-3.5" />
                Evidências Visuais
              </TabsTrigger>
              <TabsTrigger value="markdown">
                <FileText className="h-3.5 w-3.5" />
                Relatório (.md)
              </TabsTrigger>
              <TabsTrigger value="audit">
                <Clock className="h-3.5 w-3.5" />
                Trilha de Auditoria ({detail.stage_history.length})
              </TabsTrigger>
            </TabsList>
          </div>

          {/* TAB 1: Resumo e Veredito */}
          <TabsContent value="summary" className="space-y-4">
            {/* Primary Verdict Card */}
            <Card
              className={cn(
                detail.status === "CONFIRMED" && "border-emerald-500/40",
                detail.status === "DUPLICATE" && "border-[#0284C7]/40",
                detail.status === "NEEDS_HUMAN_TRIAGE" && "border-amber-500/40",
                detail.status === "FAILED" && "border-red-500/40",
              )}
            >
              <CardHeader className="pb-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">
                    {detail.status === "CONFIRMED" &&
                      "Veredito: Bug Confirmado com Prova Reproduzível"}
                    {detail.status === "DUPLICATE" &&
                      "Veredito: Ticket Duplicado Barrado via Early Exit"}
                    {detail.status === "NEEDS_HUMAN_TRIAGE" &&
                      "Veredito: Escalado com Segurança para Triagem Humana"}
                    {detail.status === "FAILED" && "Execução Interrompida com Erro"}
                    {!detail.is_terminal && "Investigação em Execução"}
                  </CardTitle>

                  {detail.qa_verdict && (
                    <Badge variant="brand" className="font-mono text-[10.5px]">
                      Independent QA Judge · Contexto Isolado
                    </Badge>
                  )}
                </div>

                <CardDescription className="pt-1 text-sm text-ink">
                  {detail.status === "FAILED" && detail.error
                    ? detail.error
                    : detail.qa_verdict
                      ? normalizeUiCopy(detail.qa_verdict.reason)
                      : detail.status === "DUPLICATE" && detail.triage
                        ? `Relato identificado como duplicata de ${detail.triage.duplicate_of_id ?? "issue existente"} antes de abrir o navegador.`
                        : latestEvent
                          ? normalizeUiCopy(latestEvent.message)
                          : "Aguardando atualização do executor."}
                </CardDescription>
              </CardHeader>

              {detail.qa_verdict?.feedback_for_retry && (
                <CardContent>
                  <div className="rounded-lg border border-hairline bg-surface-muted/50 px-3.5 py-2.5 text-xs text-ink-secondary">
                    <strong className="font-medium text-ink">Feedback do QA Judge:</strong>{" "}
                    {normalizeUiCopy(detail.qa_verdict.feedback_for_retry)}
                  </div>
                </CardContent>
              )}
            </Card>

            {/* Raw Report & Triage Grid */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm">Relato Original Recebido</CardTitle>
                  <CardDescription className="font-mono text-xs">
                    Alvo: {detail.target_url}
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <p className="whitespace-pre-wrap rounded-lg border border-hairline bg-canvas p-3.5 text-xs leading-relaxed text-ink">
                    {detail.raw_report}
                  </p>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm">Análise do Triage Agent (FastMCP)</CardTitle>
                  <CardDescription className="text-xs">
                    Classificação inicial e verificação contra o backlog
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {detail.triage ? (
                    <div className="space-y-3 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <SeverityBadge severity={detail.triage.severity} />
                        <span className="rounded-md border border-hairline bg-surface-muted px-2 py-0.5 font-mono text-[11px] text-ink">
                          rota {detail.triage.target_route}
                        </span>
                        {detail.triage.is_duplicate && (
                          <Badge variant="duplicate" className="font-mono text-[10.5px]">
                            Duplicata: {detail.triage.duplicate_of_id ?? "Sim"}
                          </Badge>
                        )}
                      </div>
                      <p className="leading-relaxed text-ink-secondary">
                        <strong className="font-medium text-ink">Hipótese:</strong>{" "}
                        {normalizeUiCopy(detail.triage.hypothesis)}
                      </p>
                    </div>
                  ) : (
                    <p className="text-xs text-ink-muted">Triagem ainda não concluída.</p>
                  )}
                </CardContent>
              </Card>
            </div>

            {/* Reproduction Attempts */}
            {detail.attempts.length > 0 && (
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm">
                    Tentativas de Reprodução ({detail.attempts.length}/{detail.max_attempts})
                  </CardTitle>
                  <CardDescription className="text-xs">
                    Navegação via Accessibility Snapshots do Playwright MCP
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {detail.attempts.map((attempt) => (
                    <div
                      key={attempt.attempt_number}
                      className="rounded-lg border border-hairline bg-canvas/60 p-3.5 space-y-2.5 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-ink">
                          Tentativa #{attempt.attempt_number}
                        </span>
                        <Badge variant={attempt.reproduced ? "confirmed" : "secondary"}>
                          {attempt.reproduced ? "Falha reproduzida" : "Sem falha observada"}
                        </Badge>
                      </div>

                      {attempt.observed_behavior && (
                        <p className="leading-relaxed text-ink-secondary">
                          <strong className="font-medium text-ink">Observado:</strong>{" "}
                          {normalizeUiCopy(attempt.observed_behavior)}
                        </p>
                      )}

                      {attempt.steps_executed.length > 0 && (
                        <div>
                          <p className="mb-1 font-medium text-ink">Passos executados:</p>
                          <ol className="list-inside list-decimal space-y-0.5 font-mono text-[11px] text-ink-secondary">
                            {attempt.steps_executed.map((step, sIdx) => (
                              <li key={`${attempt.attempt_number}-step-${sIdx}`}>{step}</li>
                            ))}
                          </ol>
                        </div>
                      )}

                      {(attempt.console_errors.length > 0 || attempt.network_errors.length > 0) && (
                        <div className="grid grid-cols-1 gap-2 pt-1 sm:grid-cols-2">
                          {attempt.console_errors.length > 0 && (
                            <div className="rounded border border-red-500/20 bg-red-500/5 p-2 font-mono text-[11px] text-red-700 dark:text-red-300">
                              <span className="block font-semibold">Console Errors:</span>
                              {attempt.console_errors.join(" | ")}
                            </div>
                          )}
                          {attempt.network_errors.length > 0 && (
                            <div className="rounded border border-red-500/20 bg-red-500/5 p-2 font-mono text-[11px] text-red-700 dark:text-red-300">
                              <span className="block font-semibold">Network Errors:</span>
                              {attempt.network_errors.join(" | ")}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* TAB 2: Código de Teste (.py) */}
          <TabsContent value="code">
            {!specArt ? (
              <Card>
                <CardContent className="py-12 text-center text-xs text-ink-secondary">
                  {detail.status === "DUPLICATE"
                    ? "Nenhum arquivo .py foi gerado porque o Early Exit encerrou a execução antes de abrir o sandbox."
                    : "Nenhum arquivo de teste .py disponível para esta execução."}
                </CardContent>
              </Card>
            ) : (
              <Card className="overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-muted/50 px-4 py-3">
                  <div className="min-w-0">
                    <p className="truncate font-mono text-xs font-semibold text-ink">
                      {specArt.name}
                    </p>
                    <p className="font-mono text-[11px] text-ink-muted">
                      e2e/.scratch/ · {formatBytes(specArt.size_bytes)}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={!highlightedSpec}
                      onClick={() =>
                        highlightedSpec && void handleCopyText(highlightedSpec.raw, "code")
                      }
                    >
                      {copiedCode ? (
                        <Check className="h-3.5 w-3.5" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                      {copiedCode ? "Código copiado" : "Copiar código"}
                    </Button>
                    <Button
                      variant="default"
                      size="sm"
                      disabled={downloadingName === specArt.name}
                      onClick={() => void handleDownload(specArt)}
                    >
                      <Download className="h-3.5 w-3.5" />
                      Baixar .py
                    </Button>
                  </div>
                </div>

                {specTextState.loading ? (
                  <div className="flex items-center justify-center gap-2 py-12 text-xs text-ink-secondary">
                    <Loader2 className="h-4 w-4 animate-spin text-[#0D9488]" />
                    Carregando código de teste autenticado...
                  </div>
                ) : specTextState.error ? (
                  <div className="p-6 text-xs text-red-700 dark:text-red-300">
                    {specTextState.error}
                  </div>
                ) : highlightedSpec ? (
                  <div
                    data-testid="spec-code-viewer"
                    className="code-syntax flex overflow-x-auto bg-canvas/80 font-mono text-xs leading-6"
                  >
                    <div
                      aria-hidden="true"
                      className="select-none border-r border-hairline bg-surface-muted/40 px-3 py-4 text-right text-ink-muted tabular-nums"
                    >
                      {Array.from({ length: highlightedSpec.linesCount }, (_, idx) => (
                        <div key={idx + 1}>{idx + 1}</div>
                      ))}
                    </div>
                    <pre className="m-0 flex-1 p-4 text-ink">
                      <code
                        // hljs.highlight escapes HTML entities in input source before adding token spans.
                        dangerouslySetInnerHTML={{ __html: highlightedSpec.html }}
                      />
                    </pre>
                  </div>
                ) : null}
              </Card>
            )}
          </TabsContent>

          {/* TAB 3: Evidências Visuais */}
          <TabsContent value="evidence" className="space-y-4">
            {!screenshotArt && !videoArt && !traceArt && !reportJsonArt ? (
              <Card>
                <CardContent className="py-12 text-center text-xs text-ink-secondary">
                  {detail.status === "DUPLICATE"
                    ? "Sem capturas de navegador: ticket encerrado via Early Exit com zero sessões Chromium."
                    : "Nenhuma evidência visual ou pacote de trace retido nesta execução."}
                </CardContent>
              </Card>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  {/* Screenshot Blob Preview */}
                  {screenshotArt && (
                    <Card className="overflow-hidden">
                      <CardHeader className="flex flex-row items-center justify-between space-y-0 border-b border-hairline bg-surface-muted/40 py-3">
                        <div className="min-w-0">
                          <CardTitle className="truncate font-mono text-xs">
                            {screenshotArt.name}
                          </CardTitle>
                          <CardDescription className="font-mono text-[11px]">
                            Screenshot em falha · {formatBytes(screenshotArt.size_bytes)}
                          </CardDescription>
                        </div>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => void handleDownload(screenshotArt)}
                          disabled={downloadingName === screenshotArt.name}
                        >
                          <Download className="h-3.5 w-3.5" />
                          Baixar PNG
                        </Button>
                      </CardHeader>
                      <CardContent className="p-4 pt-4">
                        {screenshotBlobState.loading ? (
                          <div className="flex h-52 items-center justify-center gap-2 text-xs text-ink-secondary">
                            <Loader2 className="h-4 w-4 animate-spin text-[#0D9488]" />
                            Carregando imagem com X-Tenant-ID...
                          </div>
                        ) : screenshotBlobState.error ? (
                          <div className="flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300">
                            <AlertTriangle className="h-4 w-4 shrink-0" />
                            {screenshotBlobState.error}
                          </div>
                        ) : screenshotBlobState.objectUrl ? (
                          <img
                            data-testid="evidence-screenshot-img"
                            src={screenshotBlobState.objectUrl}
                            alt={`Captura de falha do relatório ${detail.report_id}`}
                            className="max-h-96 w-full rounded-lg border border-hairline bg-canvas object-contain"
                          />
                        ) : null}
                      </CardContent>
                    </Card>
                  )}

                  {/* Video Blob Preview */}
                  {videoArt && (
                    <Card className="overflow-hidden">
                      <CardHeader className="flex flex-row items-center justify-between space-y-0 border-b border-hairline bg-surface-muted/40 py-3">
                        <div className="min-w-0">
                          <CardTitle className="truncate font-mono text-xs">
                            {videoArt.name}
                          </CardTitle>
                          <CardDescription className="font-mono text-[11px]">
                            Gravação WebM · {formatBytes(videoArt.size_bytes)}
                          </CardDescription>
                        </div>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => void handleDownload(videoArt)}
                          disabled={downloadingName === videoArt.name}
                        >
                          <Film className="h-3.5 w-3.5" />
                          Baixar .webm
                        </Button>
                      </CardHeader>
                      <CardContent className="p-4 pt-4">
                        {videoBlobState.loading ? (
                          <div className="flex h-52 items-center justify-center gap-2 text-xs text-ink-secondary">
                            <Loader2 className="h-4 w-4 animate-spin text-[#0D9488]" />
                            Carregando vídeo...
                          </div>
                        ) : videoBlobState.objectUrl ? (
                          <video
                            src={videoBlobState.objectUrl}
                            controls
                            preload="metadata"
                            className="max-h-96 w-full rounded-lg border border-hairline bg-black"
                          >
                            <track kind="captions" />
                          </video>
                        ) : (
                          <p className="py-8 text-center text-xs text-ink-secondary">
                            {videoBlobState.error ??
                              "Use o botão acima para baixar a gravação .webm."}
                          </p>
                        )}
                      </CardContent>
                    </Card>
                  )}
                </div>

                {/* Trace & JSON Download Bundle Row */}
                {(traceArt || reportJsonArt) && (
                  <Card>
                    <CardHeader className="pb-3">
                      <CardTitle className="text-sm">Pacotes de Diagnóstico e Manifesto</CardTitle>
                      <CardDescription className="text-xs">
                        Downloads autenticados com isolamento multi-tenant ({tenantId})
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="flex flex-wrap gap-3">
                      {traceArt && (
                        <Button
                          variant="outline"
                          onClick={() => void handleDownload(traceArt)}
                          disabled={downloadingName === traceArt.name}
                        >
                          <FileArchive className="h-4 w-4 text-[#0D9488] dark:text-[#2DD4BF]" />
                          Baixar {traceArt.name} ({formatBytes(traceArt.size_bytes)})
                        </Button>
                      )}
                      {reportJsonArt && (
                        <Button
                          variant="outline"
                          onClick={() => void handleDownload(reportJsonArt)}
                          disabled={downloadingName === reportJsonArt.name}
                        >
                          <FileJson className="h-4 w-4 text-[#0D9488] dark:text-[#2DD4BF]" />
                          Baixar Manifesto JSON ({formatBytes(reportJsonArt.size_bytes)})
                        </Button>
                      )}
                    </CardContent>
                  </Card>
                )}
              </>
            )}
          </TabsContent>

          {/* TAB 4: Relatório (.md) */}
          <TabsContent value="markdown">
            {!reportMdArt ? (
              <Card>
                <CardContent className="py-12 text-center text-xs text-ink-secondary">
                  Relatório em Markdown ainda não publicado para esta investigação.
                </CardContent>
              </Card>
            ) : (
              <Card className="overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-muted/50 px-4 py-3">
                  <div>
                    <p className="font-mono text-xs font-semibold text-ink">{reportMdArt.name}</p>
                    <p className="font-mono text-[11px] text-ink-muted">
                      Markdown seguro (sem HTML bruto) · {formatBytes(reportMdArt.size_bytes)}
                    </p>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleDownload(reportMdArt)}
                    disabled={downloadingName === reportMdArt.name}
                  >
                    <Download className="h-3.5 w-3.5" />
                    Baixar .md
                  </Button>
                </div>

                <CardContent className="pt-6">
                  {markdownTextState.loading ? (
                    <div className="flex items-center justify-center gap-2 py-10 text-xs text-ink-secondary">
                      <Loader2 className="h-4 w-4 animate-spin text-[#0D9488]" />
                      Renderizando relatório Markdown...
                    </div>
                  ) : markdownTextState.error ? (
                    <p className="text-xs text-red-700 dark:text-red-300">
                      {markdownTextState.error}
                    </p>
                  ) : markdownTextState.content ? (
                    <article
                      data-testid="markdown-report-viewer"
                      className="space-y-3 text-sm leading-relaxed text-ink"
                    >
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm]}
                        components={{
                          h1: ({ children }) => (
                            <h2 className="border-b border-hairline pb-2 text-lg font-semibold tracking-tight text-ink">
                              {children}
                            </h2>
                          ),
                          h2: ({ children }) => (
                            <h3 className="pt-3 text-base font-semibold tracking-tight text-ink">
                              {children}
                            </h3>
                          ),
                          h3: ({ children }) => (
                            <h4 className="pt-2 text-sm font-semibold text-ink">{children}</h4>
                          ),
                          p: ({ children }) => (
                            <p className="text-sm leading-relaxed text-ink-secondary">{children}</p>
                          ),
                          ul: ({ children }) => (
                            <ul className="list-inside list-disc space-y-1 text-sm text-ink-secondary">
                              {children}
                            </ul>
                          ),
                          ol: ({ children }) => (
                            <ol className="list-inside list-decimal space-y-1 text-sm text-ink-secondary">
                              {children}
                            </ol>
                          ),
                          code: ({ children, className }) => {
                            const isBlock = Boolean(className);
                            if (isBlock) {
                              return (
                                <code className="block overflow-x-auto rounded-lg border border-hairline bg-canvas p-3 font-mono text-xs text-ink">
                                  {children}
                                </code>
                              );
                            }
                            return (
                              <code className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-xs text-ink">
                                {children}
                              </code>
                            );
                          },
                          blockquote: ({ children }) => (
                            <blockquote className="border-l-2 border-[#0D9488] pl-3 italic text-ink-secondary">
                              {children}
                            </blockquote>
                          ),
                        }}
                      >
                        {normalizeUiCopy(markdownTextState.content)}
                      </ReactMarkdown>
                    </article>
                  ) : null}
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* TAB 5: Trilha de Auditoria */}
          <TabsContent value="audit">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm">Trilha Cronológica de Execução</CardTitle>
                <CardDescription className="text-xs">
                  Eventos persistidos em SQLite durante as transições de estágio do grafo LangGraph
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Separator className="mb-4" />
                {detail.stage_history.length === 0 ? (
                  <p className="py-6 text-center text-xs text-ink-muted">
                    Nenhum evento registrado até o momento.
                  </p>
                ) : (
                  <ol className="space-y-3">
                    {detail.stage_history.map((event, idx) => (
                      <li
                        key={`${event.timestamp}-${idx}`}
                        className="flex flex-col gap-2 rounded-lg border border-hairline bg-canvas/60 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                      >
                        <div className="space-y-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <StatusBadge status={event.status} />
                            <span className="rounded border border-hairline bg-surface px-1.5 py-0.5 font-mono text-[10.5px] text-ink-secondary">
                              stage: {event.stage}
                            </span>
                            {event.attempt > 0 && (
                              <span className="rounded border border-hairline bg-surface px-1.5 py-0.5 font-mono text-[10.5px] text-ink-secondary tabular-nums">
                                tentativa {event.attempt}
                              </span>
                            )}
                          </div>
                          <p className="text-xs leading-relaxed text-ink">
                            {normalizeUiCopy(event.message)}
                          </p>
                        </div>

                        <time
                          dateTime={event.timestamp}
                          className="shrink-0 font-mono text-[11px] text-ink-muted tabular-nums"
                        >
                          {formatDateTime(event.timestamp)}
                        </time>
                      </li>
                    ))}
                  </ol>
                )}
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
