import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Building2,
  CheckCircle2,
  Clock,
  Coins,
  Cpu,
  Database,
  KeyRound,
  Lock,
  Network,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Users,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { StatusBadge } from "@/components/app/StatusBadge";
import { useTenant } from "@/components/tenant-provider";
import { useTheme } from "@/components/theme-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  fetchGovernanceSummary,
  fetchWorkspaces,
  type GovernanceAuditEvent,
  type GovernanceSummaryResponse,
  type IsolationModel,
  type ReportStatus,
  TERMINAL_REPORT_STATUSES,
  type WorkspacePlan,
  type WorkspaceSummary,
} from "@/lib/api";
import { formatDateTime, formatTokens, normalizeUiCopy } from "@/lib/format";
import { cn } from "@/lib/utils";

// Transparent public paid-tier reference rates (USD per 1M tokens, fast 70B-class tier).
const REF_USD_PER_1M_INPUT = 0.59;
const REF_USD_PER_1M_OUTPUT = 0.79;

type AuditStatusFilter =
  | "ALL"
  | "CONFIRMED"
  | "DUPLICATE"
  | "NEEDS_HUMAN_TRIAGE"
  | "FAILED"
  | "IN_PROGRESS";

const AUDIT_STATUS_OPTIONS: ReadonlyArray<{ key: AuditStatusFilter; label: string }> = [
  { key: "ALL", label: "Todos" },
  { key: "CONFIRMED", label: "CONFIRMED" },
  { key: "DUPLICATE", label: "DUPLICATE" },
  { key: "NEEDS_HUMAN_TRIAGE", label: "NEEDS_HUMAN_TRIAGE" },
  { key: "FAILED", label: "FAILED" },
  { key: "IN_PROGRESS", label: "Em andamento" },
];

const ACTIVE_ENTERPRISE_CAPABILITIES = [
  {
    title: "Multi-tenancy Pool Model",
    detail: "Segregação por X-Tenant-ID em listagem, detalhe e artefatos com retorno HTTP 404 cross-tenant.",
  },
  {
    title: "Audit Logs Estruturados",
    detail: "Histórico cronológico de estágios e trilha global persistidos em SQLite WAL.",
  },
  {
    title: "Sandbox Isolado",
    detail: "Rede interna sandbox-net, timeout rígido de 45s, STRICT_MSGPACK e diretório descartável e2e/.scratch/.",
  },
  {
    title: "Cost e Token Attribution",
    detail: "Contabilização de tokens de entrada/saída, taxa de Early Exit e estimativa transparente por tenant.",
  },
  {
    title: "Independent QA Judge",
    detail: "Isolamento total de contexto (sem histórico do Repro Agent) e guardrail contra falsos positivos.",
  },
] as const;

const ROADMAP_ENTERPRISE_CAPABILITIES = [
  {
    title: "SSO SAML 2.0 / OIDC",
    detail: "Federação corporativa com Okta, Entra ID e Google Workspace com mapeamento de grupos.",
  },
  {
    title: "Provisionamento SCIM 2.0",
    detail: "Criação, atualização e revogação automática de contas e workspaces organizacionais.",
  },
  {
    title: "RBAC por Organização",
    detail: "Perfis dedicados (Admin, QA Lead, Auditor, Viewer) com políticas finas por tenant.",
  },
  {
    title: "MCP OAuth 2.1",
    detail: "Autenticação delegada e escopos granulares por ferramenta MCP conectada ao workspace.",
  },
  {
    title: "Isolamento Bridge / Silo e SIEM",
    detail: "Schemas ou bancos PostgreSQL dedicados por cliente e streaming contínuo de auditoria para SIEM.",
  },
] as const;

function estimatePaidReferenceUsd(inputTokens: number, outputTokens: number): number {
  return (
    (Math.max(0, inputTokens) / 1_000_000) * REF_USD_PER_1M_INPUT +
    (Math.max(0, outputTokens) / 1_000_000) * REF_USD_PER_1M_OUTPUT
  );
}

function formatUsd(value: number): string {
  if (value === 0) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(2)}`;
}

function planBadgeVariant(plan: WorkspacePlan): "indigo" | "secondary" | "outline" {
  if (plan === "Enterprise") return "indigo";
  if (plan === "Pro") return "secondary";
  return "outline";
}

function isolationBadgeVariant(model: IsolationModel): "indigo" | "confirmed" | "outline" {
  if (model === "Silo") return "confirmed";
  if (model === "Bridge") return "indigo";
  return "outline";
}

function formatAuditAction(action: string): string {
  const map: Record<string, string> = {
    REPORT_CONFIRMED: "Bug confirmado",
    EARLY_EXIT_DUPLICATE: "Early Exit duplicata",
    HARD_LIMIT_ESCALATION: "Escalonamento seguro",
    REPORT_FAILED: "Falha de execução",
    REPORT_IN_PROGRESS: "Em andamento",
  };
  return map[action] ?? action;
}

interface TenantChartRow {
  tenantId: string;
  name: string;
  shortName: string;
  plan: WorkspacePlan;
  isolation: IsolationModel;
  runsCount: number;
  earlyExitRatePct: number;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  paidRefUsd: number;
}

interface TenantTooltipPayloadEntry {
  payload?: TenantChartRow;
}

function TenantConsumptionTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: ReadonlyArray<TenantTooltipPayloadEntry>;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload;
  if (!row) return null;

  return (
    <div className="rounded-lg border border-hairline bg-surface px-3 py-2 text-xs shadow-md">
      <p className="font-semibold text-ink">{row.name}</p>
      <p className="font-mono text-[10.5px] text-ink-muted">
        {row.tenantId} · {row.plan} ({row.isolation})
      </p>
      <div className="mt-1.5 space-y-1 font-mono text-[11px] tabular-nums">
        <p className="text-ink">Execuções: {row.runsCount}</p>
        <p className="text-[#4F46E5] dark:text-[#818CF8]">
          Entrada: {formatTokens(row.inputTokens)} tokens
        </p>
        <p className="text-emerald-600 dark:text-emerald-400">
          Saída: {formatTokens(row.outputTokens)} tokens
        </p>
        <p className="text-ink-secondary">
          Free Tier: $0.00 (ref. pago: {formatUsd(row.paidRefUsd)})
        </p>
      </div>
    </div>
  );
}

export function GovernancePage() {
  const navigate = useNavigate();
  const { setTenantId } = useTenant();
  const { theme } = useTheme();
  const isDark = theme === "dark";

  const [summary, setSummary] = useState<GovernanceSummaryResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [auditSearch, setAuditSearch] = useState("");
  const [auditTenantFilter, setAuditTenantFilter] = useState<string>("ALL");
  const [auditStatusFilter, setAuditStatusFilter] = useState<AuditStatusFilter>("ALL");

  const loadGovernance = useCallback(async (signal?: AbortSignal, silent = false) => {
    if (!silent) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    try {
      const [govData, wsList] = await Promise.all([
        fetchGovernanceSummary(50, signal),
        fetchWorkspaces(signal),
      ]);
      if (signal?.aborted) return;
      setSummary(govData);
      setWorkspaces(wsList);
      setError(null);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setError(err instanceof Error ? err.message : "Falha ao carregar telemetria de governança.");
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadGovernance(controller.signal, false);
    return () => controller.abort();
  }, [loadGovernance]);

  const workspaceById = useMemo(() => {
    const map = new Map<string, WorkspaceSummary>();
    for (const ws of workspaces) {
      map.set(ws.tenant_id, ws);
    }
    return map;
  }, [workspaces]);

  const chartPalette = useMemo(
    () => ({
      grid: isDark ? "#27272a" : "#e4e4e7",
      tick: isDark ? "#a1a1aa" : "#52525b",
      inputBar: isDark ? "#818cf8" : "#4f46e5",
      outputBar: isDark ? "#34d399" : "#10b981",
      cursorFill: isDark ? "rgba(255, 255, 255, 0.04)" : "rgba(9, 9, 11, 0.04)",
    }),
    [isDark],
  );

  const tenantRows = useMemo<TenantChartRow[]>(() => {
    if (!summary) return [];
    return summary.tenant_consumption.map((item) => {
      const ws = workspaceById.get(item.tenant_id);
      const name = ws?.name ?? item.workspace_name;
      const shortName =
        name.length > 16 ? `${name.split(" ")[0] ?? name}` : name;
      const earlyExitRatePct =
        item.runs_count > 0 ? Math.round((item.early_exit_count / item.runs_count) * 100) : 0;
      return {
        tenantId: item.tenant_id,
        name,
        shortName,
        plan: ws?.plan ?? item.plan,
        isolation: ws?.isolation_model ?? item.isolation_model,
        runsCount: item.runs_count,
        earlyExitRatePct,
        inputTokens: item.input_tokens,
        outputTokens: item.output_tokens,
        totalTokens: item.total_tokens,
        paidRefUsd: estimatePaidReferenceUsd(item.input_tokens, item.output_tokens),
      };
    });
  }, [summary, workspaceById]);

  const availableAuditTenants = useMemo(() => {
    const ids = new Set<string>();
    for (const row of tenantRows) ids.add(row.tenantId);
    for (const ev of summary?.recent_audit_events ?? []) ids.add(ev.tenant_id);
    return Array.from(ids);
  }, [tenantRows, summary?.recent_audit_events]);

  const filteredAuditEvents = useMemo<GovernanceAuditEvent[]>(() => {
    const events = summary?.recent_audit_events ?? [];
    const query = auditSearch.trim().toLowerCase();

    return events.filter((ev) => {
      if (auditTenantFilter !== "ALL" && ev.tenant_id !== auditTenantFilter) {
        return false;
      }
      if (auditStatusFilter === "IN_PROGRESS") {
        if (TERMINAL_REPORT_STATUSES.has(ev.status as ReportStatus)) return false;
      } else if (auditStatusFilter !== "ALL" && ev.status !== auditStatusFilter) {
        return false;
      }
      if (query) {
        const hay =
          `${ev.report_id} ${ev.tenant_id} ${ev.action} ${formatAuditAction(ev.action)} ${ev.status} ${normalizeUiCopy(ev.summary)}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });
  }, [summary?.recent_audit_events, auditTenantFilter, auditStatusFilter, auditSearch]);

  function handleOpenAuditRun(ev: GovernanceAuditEvent) {
    setTenantId(ev.tenant_id);
    navigate(`/app/runs/${ev.report_id}`);
  }

  function handleSwitchToWorkspace(targetTenantId: string) {
    setTenantId(targetTenantId);
    navigate("/app");
  }

  if (loading) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <Card>
          <CardContent className="py-14 text-center text-sm text-ink-secondary">
            Carregando painel do Control Plane e governança multi-tenant...
          </CardContent>
        </Card>
      </div>
    );
  }

  if (error || !summary) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <Card className="border-red-500/30 bg-red-500/5">
          <CardContent className="flex flex-col items-center justify-center py-12 text-center">
            <AlertTriangle className="h-6 w-6 text-red-600 dark:text-red-400" />
            <h1 className="mt-3 text-base font-semibold text-ink">
              Erro ao consultar o resumo de governança
            </h1>
            <p className="mt-1.5 text-xs text-red-700 dark:text-red-300">
              {error ?? "Resposta indisponível em /api/v1/governance/summary."}
            </p>
            <Button
              variant="outline"
              size="sm"
              className="mt-4"
              onClick={() => void loadGovernance(undefined, false)}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Tentar novamente
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  const totalPaidRefUsd = estimatePaidReferenceUsd(
    summary.total_input_tokens,
    summary.total_output_tokens,
  );
  const { policies } = summary;

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
      {/* Control Plane Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
              Control Plane
            </span>
            <Badge variant="confirmed" className="font-mono text-[10.5px]">
              Multi-Tenant Ativo · {tenantRows.length} Workspaces
            </Badge>
          </div>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            Governança e Controle Global
          </h1>
          <p className="mt-1 text-sm text-ink-secondary">
            Atribuição de uso por tenant, guardrails ativos de IA, prontidão Enterprise e trilha de
            auditoria global. Atualizado em{" "}
            <span className="font-mono text-xs text-ink tabular-nums">
              {formatDateTime(summary.generated_at)}
            </span>
            .
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadGovernance(undefined, true)}
          disabled={refreshing}
          className="shrink-0"
        >
          <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
          Atualizar
        </Button>
      </div>

      {/* Top 4 Global Summary KPIs */}
      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Execuções Globais</span>
              <Activity className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
            </div>
            <p
              data-testid="gov-kpi-total-runs"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {summary.total_runs}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              {summary.verdict_distribution.confirmed} confirmados ·{" "}
              {summary.verdict_distribution.duplicate} duplicatas
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Tokens Acumulados</span>
              <Coins className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
            </div>
            <p
              data-testid="gov-kpi-total-tokens"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {formatTokens(summary.total_tokens)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              In {formatTokens(summary.total_input_tokens)} · Out{" "}
              {formatTokens(summary.total_output_tokens)}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Taxa de Early Exit</span>
              <Zap className="h-4 w-4 text-violet-600 dark:text-violet-400" />
            </div>
            <p
              data-testid="gov-kpi-early-exit"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {Math.round(summary.early_exit_rate * 100)}%
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              {summary.early_exit_count} duplicatas barradas sem browser
            </p>
          </CardContent>
        </Card>

        <Card className="border-emerald-500/35">
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Custo Real (Free Tier)</span>
              <ShieldCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            </div>
            <p
              data-testid="gov-kpi-free-tier-cost"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-emerald-600 dark:text-emerald-400 tabular-nums sm:text-3xl"
            >
              $0.00
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              Ref. tier pago: {formatUsd(totalPaidRefUsd)}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* BLOCO 1: Atribuição de Uso e Custos por Tenant */}
      <section aria-labelledby="bloco-tenant-usage" className="mt-8 space-y-4">
        <div>
          <h2 id="bloco-tenant-usage" className="text-lg font-semibold tracking-tight text-ink">
            Atribuição de Uso e Custos por Tenant
          </h2>
          <p className="mt-0.5 text-xs text-ink-secondary">
            Consumo de tokens e eficiência por workspace com transparência total entre Free Tier
            real ($0.00) e estimativa de referência em tier pago.
          </p>
        </div>

        <Card data-testid="governance-tenant-chart">
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">Consumo de Tokens por Workspace (Entrada vs Saída)</CardTitle>
            <CardDescription className="text-xs">
              Comparativo direto entre os tenants provisionados neste ambiente
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="h-[280px] w-full min-w-0">
              <ResponsiveContainer
                width="100%"
                height={280}
                initialDimension={{ width: 640, height: 280 }}
              >
                <BarChart
                  data={tenantRows}
                  margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
                  barGap={6}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    vertical={false}
                    stroke={chartPalette.grid}
                  />
                  <XAxis
                    dataKey="shortName"
                    tick={{ fill: chartPalette.tick, fontSize: 11 }}
                    axisLine={{ stroke: chartPalette.grid }}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tickFormatter={(val: number) =>
                      val >= 1000 ? `${(val / 1000).toFixed(1)}k` : String(val)
                    }
                    tick={{ fill: chartPalette.tick, fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: chartPalette.cursorFill }}
                    content={<TenantConsumptionTooltip />}
                  />
                  <Legend
                    wrapperStyle={{ fontSize: "11px", paddingTop: "8px" }}
                    iconType="circle"
                  />
                  <Bar
                    dataKey="inputTokens"
                    name="Tokens de entrada"
                    fill={chartPalette.inputBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={36}
                    isAnimationActive={false}
                  />
                  <Bar
                    dataKey="outputTokens"
                    name="Tokens de saída"
                    fill={chartPalette.outputBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={36}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
            {summary.total_runs === 0 && (
              <p className="mt-2 text-center text-xs text-ink-muted">
                Nenhuma investigação registrada ainda neste banco. Execute um cenário em Nova
                Investigação para popular a telemetria por tenant.
              </p>
            )}
          </CardContent>
        </Card>

        <Card className="overflow-hidden" data-testid="governance-tenants-table">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-hairline bg-surface-muted/40 text-[11px] font-medium uppercase tracking-wider text-ink-muted">
                  <th className="px-4 py-3">Workspace</th>
                  <th className="px-4 py-3">Plano / Isolamento</th>
                  <th className="px-4 py-3 text-right">Execuções</th>
                  <th className="px-4 py-3 text-right">Early Exit</th>
                  <th className="px-4 py-3 text-right">Entrada</th>
                  <th className="px-4 py-3 text-right">Saída</th>
                  <th className="px-4 py-3 text-right">Total</th>
                  <th className="px-4 py-3 text-right">Custo Estimado</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {tenantRows.map((row) => {
                  const consumption = summary.tenant_consumption.find(
                    (item) => item.tenant_id === row.tenantId,
                  );
                  const confirmed = consumption?.confirmed_count ?? 0;
                  const earlyExits = consumption?.early_exit_count ?? 0;

                  return (
                    <tr
                      key={row.tenantId}
                      data-testid={`gov-tenant-row-${row.tenantId}`}
                      className="transition-colors hover:bg-surface-muted/40"
                    >
                      <td className="px-4 py-3.5">
                        <div className="flex items-center gap-2">
                          <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-hairline bg-surface-muted text-[#4F46E5] dark:text-[#818CF8]">
                            <Building2 className="h-3.5 w-3.5" />
                          </span>
                          <div className="min-w-0">
                            <button
                              type="button"
                              onClick={() => handleSwitchToWorkspace(row.tenantId)}
                              className="inline-flex items-center gap-1 font-semibold text-ink hover:text-[#4F46E5] dark:hover:text-[#818CF8] cursor-pointer"
                            >
                              <span>{row.name}</span>
                              <ArrowUpRight className="h-3 w-3 shrink-0 text-ink-muted" />
                            </button>
                            <p className="font-mono text-[10.5px] text-ink-muted">{row.tenantId}</p>
                          </div>
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5">
                        <div className="flex items-center gap-1.5">
                          <Badge variant={planBadgeVariant(row.plan)} className="text-[10.5px]">
                            {row.plan}
                          </Badge>
                          <Badge
                            variant={isolationBadgeVariant(row.isolation)}
                            className="font-mono text-[10.5px]"
                          >
                            {row.isolation}
                          </Badge>
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums">
                        <div className="font-semibold text-ink">{row.runsCount}</div>
                        <div className="text-[10px] text-ink-muted">{confirmed} confirmados</div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums">
                        <div className="text-ink">{row.earlyExitRatePct}%</div>
                        <div className="text-[10px] text-ink-muted">
                          {earlyExits}/{row.runsCount}
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-ink-secondary tabular-nums">
                        {formatTokens(row.inputTokens)}
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-ink-secondary tabular-nums">
                        {formatTokens(row.outputTokens)}
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono font-semibold text-ink tabular-nums">
                        {formatTokens(row.totalTokens)}
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono tabular-nums">
                        <div className="font-semibold text-emerald-600 dark:text-emerald-400">
                          $0.00{" "}
                          <span className="font-sans text-[10px] font-medium text-ink-muted">
                            (Free Tier)
                          </span>
                        </div>
                        <div className="text-[10px] text-ink-muted">
                          Ref. pago: {formatUsd(row.paidRefUsd)}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="border-t border-hairline bg-surface-muted/30 px-4 py-2.5 text-[11px] text-ink-muted">
            Nota de transparência: neste ambiente todas as chamadas operam em Free Tier ($0.00) via
            Groq e Gemini Flash. A coluna de referência calcula o equivalente em tier pago padrão
            ($0.59 por 1M tokens de entrada e $0.79 por 1M tokens de saída).
          </div>
        </Card>
      </section>

      {/* BLOCO 2: Governança de Workloads de IA e Segurança Ativa */}
      <section aria-labelledby="bloco-ai-policies" className="mt-8 space-y-4">
        <div>
          <h2 id="bloco-ai-policies" className="text-lg font-semibold tracking-tight text-ink">
            Governança de Workloads de IA e Segurança Ativa
          </h2>
          <p className="mt-0.5 text-xs text-ink-secondary">
            Políticas determinísticas carregadas ao vivo a partir das variáveis e guardrails do
            servidor FastAPI.
          </p>
        </div>

        <div
          data-testid="governance-policies-grid"
          className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3"
        >
          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <ShieldAlert className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Hard Limit Determinístico
                </span>
                <Badge variant="confirmed" className="font-mono text-[10px]">
                  &le; {policies.max_repro_attempts}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Limite rígido de {policies.max_repro_attempts} tentativas no ciclo Repro, Test
                Writer e QA Judge. Ao atingir o teto, o ticket escala para{" "}
                <code>NEEDS_HUMAN_TRIAGE</code>.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <Database className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Checkpointer STRICT_MSGPACK
                </span>
                <Badge
                  variant={policies.strict_msgpack ? "confirmed" : "triage"}
                  className="font-mono text-[10px]"
                >
                  {policies.strict_msgpack ? "ATIVO" : "DESATIVADO"}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Serializador <code>JsonPlusSerializer</code> com <code>pickle_fallback=False</code>{" "}
                e allowlist restrita aos 5 contratos Pydantic oficiais do orquestrador.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <Network className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Rede Interna Sandbox
                </span>
                <Badge variant="indigo" className="font-mono text-[10px]">
                  timeout {policies.sandbox_timeout_seconds}s
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Execução confinada em <code className="text-ink">{policies.sandbox_network}</code>{" "}
                e specs descartáveis em <code>e2e/.scratch/</code> sem portas da target-app no host.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <Lock className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Proteção Path Traversal
                </span>
                <Badge
                  variant={policies.path_traversal_defense ? "confirmed" : "failed"}
                  className="font-mono text-[10px]"
                >
                  {policies.path_traversal_defense ? "HTTP 403 ATIVO" : "INATIVO"}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Middleware ASGI sobre <code>raw_path</code> aliado a verificação{" "}
                <code>is_relative_to</code>, bloqueio de symlinks, dotfiles e acesso cross-report.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <Users className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Isolamento X-Tenant-ID e QA Judge
                </span>
                <Badge
                  variant={policies.qa_judge_context_isolation ? "confirmed" : "triage"}
                  className="font-mono text-[10px]"
                >
                  ISOLADO
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Consultas e artefatos exigem posse pelo header <code>X-Tenant-ID</code> (HTTP 404
                cross-tenant). O QA Judge nunca recebe o histórico ou CoT do Repro Agent.
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-xs font-semibold text-ink">
                  <Cpu className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                  Roteamento LLM Free Tier
                </span>
                <Badge variant="indigo" className="font-mono text-[10px]">
                  {policies.llm_primary_provider.toUpperCase()} -&gt;{" "}
                  {policies.llm_fallback_provider.toUpperCase()}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Provedor primário <strong>{policies.llm_primary_provider}</strong> com fallback
                automático para <strong>{policies.llm_fallback_provider}</strong> em erros HTTP 429
                e navegação textual via Accessibility Snapshots.
              </p>
            </CardContent>
          </Card>
        </div>
      </section>

      {/* BLOCO 3: Prontidão Enterprise */}
      <section aria-labelledby="bloco-enterprise-readiness" className="mt-8 space-y-4">
        <div>
          <h2
            id="bloco-enterprise-readiness"
            className="text-lg font-semibold tracking-tight text-ink"
          >
            Prontidão Enterprise
          </h2>
          <p className="mt-0.5 text-xs text-ink-secondary">
            Separação transparente entre controles ativos neste ambiente e módulos arquitetados para
            expansão corporativa.
          </p>
        </div>

        <div
          data-testid="governance-enterprise-matrix"
          className="grid grid-cols-1 gap-4 lg:grid-cols-2"
        >
          <Card className="border-emerald-500/30">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">Implementado e Ativo neste Ambiente</CardTitle>
                <Badge variant="confirmed" className="font-mono text-[10px]">
                  Em produção local
                </Badge>
              </div>
              <CardDescription className="text-xs">
                Controles verificados pela suíte automatizada de testes unitários e E2E
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {ACTIVE_ENTERPRISE_CAPABILITIES.map((item) => (
                <div
                  key={item.title}
                  className="flex items-start gap-2.5 rounded-lg border border-hairline bg-canvas/60 p-3"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-ink">{item.title}</p>
                    <p className="mt-0.5 text-xs leading-relaxed text-ink-secondary">
                      {item.detail}
                    </p>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">Preparado para Evolução Corporativa</CardTitle>
                <Badge variant="indigo" className="font-mono text-[10px]">
                  Roadmap Enterprise
                </Badge>
              </div>
              <CardDescription className="text-xs">
                Extensões B2B previstas sobre os contratos multi-tenant já estabelecidos
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {ROADMAP_ENTERPRISE_CAPABILITIES.map((item) => (
                <div
                  key={item.title}
                  className="flex items-start gap-2.5 rounded-lg border border-hairline bg-surface-muted/30 p-3"
                >
                  <KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-[#4F46E5] dark:text-[#818CF8]" />
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-ink">{item.title}</p>
                    <p className="mt-0.5 text-xs leading-relaxed text-ink-secondary">
                      {item.detail}
                    </p>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      </section>

      {/* BLOCO 4: Trilha de Auditoria Global */}
      <section aria-labelledby="bloco-global-audit" className="mt-8 space-y-4">
        <Card className="overflow-hidden" data-testid="governance-audit-trail">
          <CardHeader className="border-b border-hairline bg-surface-muted/30 pb-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle id="bloco-global-audit" className="text-base">
                  Trilha de Auditoria Global ({filteredAuditEvents.length}/
                  {summary.recent_audit_events.length})
                </CardTitle>
                <CardDescription className="text-xs">
                  Eventos recentes consolidados de todos os workspaces. Clique em um report_id para
                  abrir a Sala de Investigação no tenant correspondente.
                </CardDescription>
              </div>

              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <select
                  aria-label="Filtrar auditoria por tenant"
                  value={auditTenantFilter}
                  onChange={(event) => setAuditTenantFilter(event.target.value)}
                  className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink focus:border-[#4F46E5] focus:outline-none focus:ring-2 focus:ring-[#4F46E5]/20"
                >
                  <option value="ALL">Todos os tenants</option>
                  {availableAuditTenants.map((tid) => (
                    <option key={tid} value={tid}>
                      {tid}
                    </option>
                  ))}
                </select>

                <div className="relative w-full sm:w-64">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                  <input
                    type="search"
                    value={auditSearch}
                    onChange={(event) => setAuditSearch(event.target.value)}
                    placeholder="Pesquisar report_id, tenant, ação..."
                    aria-label="Pesquisar na trilha de auditoria global"
                    className="w-full rounded-lg border border-hairline bg-canvas py-1.5 pl-8 pr-3 text-xs text-ink placeholder:text-ink-muted focus:border-[#4F46E5] focus:outline-none focus:ring-2 focus:ring-[#4F46E5]/20"
                  />
                </div>
              </div>
            </div>

            <div
              role="group"
              aria-label="Filtrar auditoria por status"
              className="mt-3 flex flex-wrap items-center gap-1.5"
            >
              {AUDIT_STATUS_OPTIONS.map((opt) => {
                const active = auditStatusFilter === opt.key;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setAuditStatusFilter(opt.key)}
                    className={cn(
                      "rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                      active
                        ? "border-[#4F46E5] bg-[#4F46E5]/10 text-[#4F46E5] dark:border-[#818CF8]/50 dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
                        : "border-hairline bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink",
                    )}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </CardHeader>

          {summary.recent_audit_events.length === 0 ? (
            <CardContent className="flex flex-col items-center justify-center py-12 text-center">
              <Clock className="h-5 w-5 text-ink-muted" />
              <p className="mt-2.5 text-sm font-medium text-ink">
                Nenhum evento de auditoria registrado ainda
              </p>
              <p className="mt-1 max-w-md text-xs text-ink-secondary">
                Assim que investigações forem iniciadas em qualquer workspace, os eventos aparecerão
                aqui com timestamp, tenant e link direto para o dossiê.
              </p>
            </CardContent>
          ) : filteredAuditEvents.length === 0 ? (
            <CardContent className="flex flex-col items-center justify-center py-12 text-center">
              <p className="text-sm font-medium text-ink">
                Nenhum evento corresponde aos filtros selecionados.
              </p>
              <Button
                variant="outline"
                size="sm"
                className="mt-3"
                onClick={() => {
                  setAuditSearch("");
                  setAuditTenantFilter("ALL");
                  setAuditStatusFilter("ALL");
                }}
              >
                Limpar filtros
              </Button>
            </CardContent>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-hairline bg-surface-muted/40 text-[11px] font-medium uppercase tracking-wider text-ink-muted">
                    <th className="px-4 py-3">Timestamp</th>
                    <th className="px-4 py-3">Tenant</th>
                    <th className="px-4 py-3">Relatório</th>
                    <th className="px-4 py-3">Ação / Etapa</th>
                    <th className="px-4 py-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline">
                  {filteredAuditEvents.map((ev) => (
                    <tr
                      key={ev.event_id}
                      data-testid={`audit-event-row-${ev.report_id}`}
                      className="transition-colors hover:bg-surface-muted/40"
                    >
                      <td className="whitespace-nowrap px-4 py-3 font-mono text-[11px] text-ink-muted tabular-nums">
                        {formatDateTime(ev.timestamp)}
                      </td>

                      <td className="whitespace-nowrap px-4 py-3">
                        <Badge variant="outline" className="font-mono text-[10.5px]">
                          {ev.tenant_id}
                        </Badge>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3">
                        <button
                          type="button"
                          data-testid={`audit-report-link-${ev.report_id}`}
                          onClick={() => handleOpenAuditRun(ev)}
                          className="inline-flex items-center gap-1 font-mono text-xs font-medium text-[#4F46E5] hover:underline dark:text-[#818CF8] cursor-pointer"
                        >
                          <span>{ev.report_id}</span>
                          <ArrowUpRight className="h-3 w-3 shrink-0" />
                        </button>
                      </td>

                      <td className="max-w-md px-4 py-3">
                        <p className="font-medium text-ink">{formatAuditAction(ev.action)}</p>
                        <p className="mt-0.5 line-clamp-1 text-[11px] text-ink-secondary">
                          {normalizeUiCopy(ev.summary)}
                        </p>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3">
                        <div className="flex flex-col items-start gap-1">
                          <StatusBadge status={ev.status} className="px-2 py-0 text-[10px]" />
                          <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                            {ev.attempt_count} tent. · {formatTokens(ev.total_tokens)} tok
                          </span>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </section>
    </div>
  );
}
