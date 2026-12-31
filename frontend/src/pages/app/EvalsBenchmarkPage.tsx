import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Filter,
  RefreshCw,
  Search,
  ShieldCheck,
  Terminal,
  XCircle,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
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
import { useTheme } from "@/components/theme-provider";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  type EvalScenarioItem,
  type EvalsLatestResponse,
  fetchLatestEvals,
  type ReportStatus,
} from "@/lib/api";
import { formatDateTime, formatTokens, normalizeUiCopy } from "@/lib/format";
import { cn } from "@/lib/utils";

const CATEGORY_ORDER = [
  "real_bug",
  "duplicate",
  "healthy_false_report",
  "vague_ambiguous",
] as const;

type CategoryFilter = "ALL" | (typeof CATEGORY_ORDER)[number];
type StatusFilter =
  | "ALL"
  | "PASSED"
  | "FAILED"
  | "CONFIRMED"
  | "DUPLICATE"
  | "NEEDS_HUMAN_TRIAGE";

const CATEGORY_META: Record<
  string,
  {
    label: string;
    shortLabel: string;
    badgeVariant: "confirmed" | "duplicate" | "triage" | "secondary";
  }
> = {
  real_bug: {
    label: "Bugs Reais",
    shortLabel: "Bugs Reais",
    badgeVariant: "confirmed",
  },
  duplicate: {
    label: "Duplicatas (Early Exit)",
    shortLabel: "Duplicatas",
    badgeVariant: "duplicate",
  },
  healthy_false_report: {
    label: "Relatos Falsos (Saudáveis)",
    shortLabel: "Saudáveis",
    badgeVariant: "triage",
  },
  vague_ambiguous: {
    label: "Relatos Vagos / Ambíguos",
    shortLabel: "Vagos",
    badgeVariant: "secondary",
  },
};

const STATUS_FILTERS: ReadonlyArray<{ key: StatusFilter; label: string }> = [
  { key: "ALL", label: "Todos" },
  { key: "PASSED", label: "Aprovados" },
  { key: "FAILED", label: "Falhos" },
  { key: "CONFIRMED", label: "CONFIRMED" },
  { key: "DUPLICATE", label: "DUPLICATE" },
  { key: "NEEDS_HUMAN_TRIAGE", label: "NEEDS_HUMAN_TRIAGE" },
];

function formatPercent(rate: number, digits = 0): string {
  const pct = rate * 100;
  return `${digits > 0 ? pct.toFixed(digits) : Math.round(pct)}%`;
}

function formatLatency(seconds: number): string {
  if (seconds < 1) {
    return `${Math.round(seconds * 1000)} ms`;
  }
  return `${seconds.toFixed(2).replace(".", ",")} s`;
}

function toReportStatus(value: string): ReportStatus {
  if (
    value === "CONFIRMED" ||
    value === "DUPLICATE" ||
    value === "NEEDS_HUMAN_TRIAGE" ||
    value === "FAILED" ||
    value === "QUEUED" ||
    value === "TRIAGING" ||
    value === "REPRODUCING" ||
    value === "WRITING_TEST" ||
    value === "JUDGING"
  ) {
    return value;
  }
  return "NEEDS_HUMAN_TRIAGE";
}

interface AccuracyChartRow {
  category: string;
  label: string;
  shortLabel: string;
  passed: number;
  total: number;
  accuracyPct: number;
}

interface EfficiencyChartRow {
  category: string;
  label: string;
  shortLabel: string;
  avgAttempts: number;
  avgTokens: number;
  avgLatency: number;
}

interface TooltipPayloadEntry {
  name?: string;
  value?: number;
  color?: string;
  payload?: AccuracyChartRow | EfficiencyChartRow;
}

function AccuracyTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: ReadonlyArray<TooltipPayloadEntry>;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload as AccuracyChartRow | undefined;
  if (!row) return null;

  return (
    <div className="rounded-lg border border-hairline bg-surface px-3 py-2 text-xs shadow-md">
      <p className="font-semibold text-ink">{row.label}</p>
      <div className="mt-1.5 space-y-1 font-mono text-[11px] tabular-nums">
        <p className="text-emerald-600 dark:text-emerald-400">
          Acertos: {row.passed} de {row.total} ({row.accuracyPct}%)
        </p>
        <p className="text-ink-secondary">Total na categoria: {row.total} cenários</p>
      </div>
    </div>
  );
}

function EfficiencyTooltip({
  active,
  payload,
  maxAttempts,
}: {
  active?: boolean;
  payload?: ReadonlyArray<TooltipPayloadEntry>;
  maxAttempts: number;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload as EfficiencyChartRow | undefined;
  if (!row) return null;

  return (
    <div className="rounded-lg border border-hairline bg-surface px-3 py-2 text-xs shadow-md">
      <p className="font-semibold text-ink">{row.label}</p>
      <div className="mt-1.5 space-y-1 font-mono text-[11px] tabular-nums">
        <p className="text-[#4F46E5] dark:text-[#818CF8]">
          Tentativas médias: {row.avgAttempts.toFixed(2)} / {maxAttempts}
        </p>
        <p className="text-violet-600 dark:text-violet-400">
          Tokens médios: {formatTokens(row.avgTokens)}
        </p>
        <p className="text-ink-muted">Latência média: {formatLatency(row.avgLatency)}</p>
      </div>
    </div>
  );
}

export function EvalsBenchmarkPage() {
  const { theme } = useTheme();
  const isDark = theme === "dark";

  const [evals, setEvals] = useState<EvalsLatestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>("ALL");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("ALL");
  const [searchQuery, setSearchQuery] = useState("");

  const loadEvals = useCallback(async (signal?: AbortSignal, silent = false) => {
    if (!silent) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    try {
      const data = await fetchLatestEvals(signal);
      if (signal?.aborted) return;
      setEvals(data);
      setError(null);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setError(err instanceof Error ? err.message : "Falha ao carregar o benchmark mais recente.");
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadEvals(controller.signal, false);
    return () => controller.abort();
  }, [loadEvals]);

  const chartPalette = useMemo(
    () => ({
      grid: isDark ? "#27272a" : "#e4e4e7",
      tick: isDark ? "#a1a1aa" : "#52525b",
      passedBar: isDark ? "#34d399" : "#10b981",
      totalBar: isDark ? "#3f3f46" : "#d4d4d8",
      attemptsBar: isDark ? "#818cf8" : "#4f46e5",
      tokensBar: isDark ? "#a78bfa" : "#7c3aed",
      cursorFill: isDark ? "rgba(255, 255, 255, 0.04)" : "rgba(9, 9, 11, 0.04)",
    }),
    [isDark],
  );

  const accuracyChartData = useMemo<AccuracyChartRow[]>(() => {
    if (!evals?.available) return [];
    const byCategory = evals.metrics.by_category;
    return CATEGORY_ORDER.filter((key) => byCategory[key]).map((key) => {
      const item = byCategory[key];
      const meta = CATEGORY_META[key];
      return {
        category: key,
        label: meta.label,
        shortLabel: meta.shortLabel,
        passed: item.passed,
        total: item.total,
        accuracyPct: Math.round(item.accuracy * 100),
      };
    });
  }, [evals]);

  const efficiencyChartData = useMemo<EfficiencyChartRow[]>(() => {
    if (!evals?.available) return [];
    const byCategory = evals.metrics.by_category;
    return CATEGORY_ORDER.filter((key) => byCategory[key]).map((key) => {
      const item = byCategory[key];
      const meta = CATEGORY_META[key];
      return {
        category: key,
        label: meta.label,
        shortLabel: meta.shortLabel,
        avgAttempts: Number(item.avg_attempts.toFixed(2)),
        avgTokens: Math.round(item.avg_total_tokens),
        avgLatency: item.avg_latency_seconds,
      };
    });
  }, [evals]);

  const categoryCounts = useMemo<Record<CategoryFilter, number>>(() => {
    const results = evals?.results ?? [];
    const counts: Record<CategoryFilter, number> = {
      ALL: results.length,
      real_bug: 0,
      duplicate: 0,
      healthy_false_report: 0,
      vague_ambiguous: 0,
    };
    for (const item of results) {
      if (item.category in counts) {
        counts[item.category as Exclude<CategoryFilter, "ALL">] += 1;
      }
    }
    return counts;
  }, [evals?.results]);

  const statusCounts = useMemo<Record<StatusFilter, number>>(() => {
    const results = evals?.results ?? [];
    const counts: Record<StatusFilter, number> = {
      ALL: results.length,
      PASSED: 0,
      FAILED: 0,
      CONFIRMED: 0,
      DUPLICATE: 0,
      NEEDS_HUMAN_TRIAGE: 0,
    };
    for (const item of results) {
      if (item.passed) counts.PASSED += 1;
      else counts.FAILED += 1;
      if (item.actual_status === "CONFIRMED") counts.CONFIRMED += 1;
      if (item.actual_status === "DUPLICATE") counts.DUPLICATE += 1;
      if (item.actual_status === "NEEDS_HUMAN_TRIAGE") counts.NEEDS_HUMAN_TRIAGE += 1;
    }
    return counts;
  }, [evals?.results]);

  const filteredScenarios = useMemo<EvalScenarioItem[]>(() => {
    const results = evals?.results ?? [];
    const query = searchQuery.trim().toLowerCase();

    return results.filter((item) => {
      if (categoryFilter !== "ALL" && item.category !== categoryFilter) {
        return false;
      }
      if (statusFilter === "PASSED" && !item.passed) {
        return false;
      }
      if (statusFilter === "FAILED" && item.passed) {
        return false;
      }
      if (
        (statusFilter === "CONFIRMED" ||
          statusFilter === "DUPLICATE" ||
          statusFilter === "NEEDS_HUMAN_TRIAGE") &&
        item.actual_status !== statusFilter
      ) {
        return false;
      }
      if (query) {
        const hay = `${item.id} ${normalizeUiCopy(item.title)} ${item.actual_status} ${item.expected_status}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });
  }, [evals?.results, categoryFilter, statusFilter, searchQuery]);

  if (loading) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <Card>
          <CardContent className="py-14 text-center text-sm text-ink-secondary">
            Carregando resultados da suíte de benchmarks...
          </CardContent>
        </Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <Card className="border-red-500/30 bg-red-500/5">
          <CardContent className="flex flex-col items-center justify-center py-12 text-center">
            <AlertTriangle className="h-6 w-6 text-red-600 dark:text-red-400" />
            <h1 className="mt-3 text-base font-semibold text-ink">
              Erro ao consultar os dados de benchmark
            </h1>
            <p className="mt-1.5 text-xs text-red-700 dark:text-red-300">{error}</p>
            <Button
              variant="outline"
              size="sm"
              className="mt-4"
              onClick={() => void loadEvals(undefined, false)}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Tentar novamente
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (!evals || !evals.available || evals.results.length === 0) {
    return (
      <div className="mx-auto max-w-4xl px-4 py-12 sm:px-6 lg:px-8">
        <Card data-testid="evals-empty-state">
          <CardContent className="flex flex-col items-center justify-center px-6 py-14 text-center">
            <span className="inline-flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-surface-muted text-[#4F46E5] dark:text-[#818CF8]">
              <BarChart3 className="h-5 w-5" />
            </span>
            <Badge variant="outline" className="mt-4 font-mono text-[10.5px]">
              GET /api/v1/evals/latest · available=false
            </Badge>
            <h1 className="mt-3 text-xl font-semibold tracking-tight text-ink">
              Nenhum resultado de benchmark encontrado
            </h1>
            <p className="mt-2 max-w-lg text-sm leading-relaxed text-ink-secondary">
              O arquivo <code className="text-ink">evals/results/latest.json</code> ainda não foi
              gerado neste ambiente. Execute a suíte de 14 cenários no terminal para preencher este
              painel automaticamente.
            </p>

            <div className="mt-5 w-full max-w-lg rounded-lg border border-hairline bg-canvas p-3.5 text-left font-mono text-xs text-ink">
              <div className="flex items-center gap-2 text-ink-muted">
                <Terminal className="h-3.5 w-3.5" />
                <span>Comandos para gerar o benchmark</span>
              </div>
              <pre className="mt-2 overflow-x-auto leading-relaxed text-ink">
                {`uv run python -m evals.run_evals --mode mock\nuv run python -m evals.run_evals --mode live --delay-seconds 12`}
              </pre>
            </div>

            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <Button
                variant="default"
                onClick={() => void loadEvals(undefined, false)}
                disabled={refreshing}
              >
                <RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} />
                Verificar novamente
              </Button>
              <Link to="/app" className={buttonVariants({ variant: "outline" })}>
                Voltar para Overview
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  const { metrics } = evals;
  const zeroFalsePositives = metrics.healthy_false_positives === 0;

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
      {/* Header with Run Metadata */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
              Control Plane
            </span>
            <Badge
              variant={evals.mode === "live" ? "confirmed" : "indigo"}
              className="font-mono text-[10.5px]"
              data-testid="evals-mode-badge"
            >
              Modo: {evals.mode}
            </Badge>
            <Badge variant="outline" className="font-mono text-[10.5px] tabular-nums">
              {metrics.total_scenarios} cenários · Hard Limit &le; {evals.max_attempts}
            </Badge>
          </div>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            Benchmarks e Qualidade
          </h1>
          <p className="mt-1 text-sm text-ink-secondary">
            Última execução registrada em{" "}
            <span className="font-mono text-xs text-ink tabular-nums">
              {formatDateTime(evals.generated_at)}
            </span>{" "}
            sobre <code className="text-xs text-ink">{evals.dataset_path}</code>.
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadEvals(undefined, true)}
            disabled={refreshing}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            Atualizar
          </Button>
          <Link to="/app/governance" className={buttonVariants({ variant: "outline", size: "sm" })}>
            Governança
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {/* 4 KPI Cards */}
      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Taxa Global de Acerto</span>
              <Activity className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
            </div>
            <p
              data-testid="eval-kpi-accuracy"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {formatPercent(metrics.overall_accuracy)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              {metrics.passed_scenarios}/{metrics.total_scenarios} cenários aprovados
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Confirmação de Bugs Reais
              </span>
              <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            </div>
            <p
              data-testid="eval-kpi-real-bugs"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {formatPercent(metrics.real_bug_confirmation_rate)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              {metrics.real_bug_confirmed}/{metrics.real_bug_total} bugs semeados confirmados
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Precisão em Duplicatas
              </span>
              <Zap className="h-4 w-4 text-violet-600 dark:text-violet-400" />
            </div>
            <p
              data-testid="eval-kpi-duplicates"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {formatPercent(metrics.duplicate_precision)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              Early Exit: {metrics.duplicate_early_exit_confirmed}/{metrics.duplicate_total} com 0
              browsers
            </p>
          </CardContent>
        </Card>

        <Card className={cn(zeroFalsePositives && "border-emerald-500/35")}>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Falsos Positivos</span>
              <ShieldCheck
                className={cn(
                  "h-4 w-4",
                  zeroFalsePositives
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-red-600 dark:text-red-400",
                )}
              />
            </div>
            <p
              data-testid="eval-kpi-false-positives"
              className={cn(
                "mt-2.5 font-mono text-2xl font-semibold tracking-tight tabular-nums sm:text-3xl",
                zeroFalsePositives
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-red-600 dark:text-red-400",
              )}
            >
              {formatPercent(metrics.healthy_false_positive_rate)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              {metrics.healthy_false_positives}/{metrics.healthy_total} em relatos de fluxos
              saudáveis
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Recharts Visualizations */}
      <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Chart 1: Acertos vs Total por Categoria */}
        <Card data-testid="evals-accuracy-chart">
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">Acertos vs Total por Categoria</CardTitle>
            <CardDescription className="text-xs">
              Distribuição de classificações corretas nas 4 categorias do dataset
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="h-[280px] w-full min-w-0">
              <ResponsiveContainer
                width="100%"
                height={280}
                initialDimension={{ width: 520, height: 280 }}
              >
                <BarChart
                  data={accuracyChartData}
                  margin={{ top: 8, right: 12, left: -12, bottom: 4 }}
                  barGap={6}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    vertical={false}
                    stroke={chartPalette.grid}
                  />
                  <XAxis
                    dataKey="shortLabel"
                    tick={{ fill: chartPalette.tick, fontSize: 11 }}
                    axisLine={{ stroke: chartPalette.grid }}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tick={{ fill: chartPalette.tick, fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: chartPalette.cursorFill }}
                    content={<AccuracyTooltip />}
                  />
                  <Legend
                    wrapperStyle={{ fontSize: "11px", paddingTop: "8px" }}
                    iconType="circle"
                  />
                  <Bar
                    dataKey="total"
                    name="Total"
                    fill={chartPalette.totalBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={32}
                    isAnimationActive={false}
                  />
                  <Bar
                    dataKey="passed"
                    name="Acertos"
                    fill={chartPalette.passedBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={32}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>

        {/* Chart 2: Média de Tentativas e Consumo Médio de Tokens por Categoria */}
        <Card data-testid="evals-efficiency-chart">
          <CardHeader className="pb-3">
            <CardTitle className="text-sm">Tentativas Médias e Tokens por Categoria</CardTitle>
            <CardDescription className="text-xs">
              Comparativo entre orçamento de tentativas (Hard Limit) e consumo médio de tokens
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="h-[280px] w-full min-w-0">
              <ResponsiveContainer
                width="100%"
                height={280}
                initialDimension={{ width: 520, height: 280 }}
              >
                <BarChart
                  data={efficiencyChartData}
                  margin={{ top: 8, right: 4, left: 0, bottom: 4 }}
                  barGap={6}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    vertical={false}
                    stroke={chartPalette.grid}
                  />
                  <XAxis
                    dataKey="shortLabel"
                    interval={0}
                    tick={{ fill: chartPalette.tick, fontSize: 10.5 }}
                    axisLine={{ stroke: chartPalette.grid }}
                    tickLine={false}
                  />
                  <YAxis
                    yAxisId="attempts"
                    width={24}
                    domain={[0, evals.max_attempts]}
                    allowDecimals={false}
                    tick={{ fill: chartPalette.tick, fontSize: 10.5 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    yAxisId="tokens"
                    width={36}
                    orientation="right"
                    tickFormatter={(val: number) =>
                      val >= 1000 ? `${(val / 1000).toFixed(1)}k` : String(val)
                    }
                    tick={{ fill: chartPalette.tick, fontSize: 10.5 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: chartPalette.cursorFill }}
                    content={<EfficiencyTooltip maxAttempts={evals.max_attempts} />}
                  />
                  <Legend
                    wrapperStyle={{ fontSize: "11px", paddingTop: "8px" }}
                    iconType="circle"
                  />
                  <Bar
                    yAxisId="attempts"
                    dataKey="avgAttempts"
                    name="Tentativas médias"
                    fill={chartPalette.attemptsBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={28}
                    isAnimationActive={false}
                  />
                  <Bar
                    yAxisId="tokens"
                    dataKey="avgTokens"
                    name="Tokens médios"
                    fill={chartPalette.tokensBar}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={28}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Filterable Scenarios Matrix (All 14 Scenarios) */}
      <Card className="mt-6 overflow-hidden">
        <CardHeader className="border-b border-hairline bg-surface-muted/30 pb-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle className="text-base">
                Matriz Completa de Cenários ({filteredScenarios.length}/{evals.results.length})
              </CardTitle>
              <CardDescription className="text-xs">
                Média global: {metrics.avg_attempts.toFixed(2)} tentativas ·{" "}
                {formatTokens(metrics.avg_total_tokens)} tokens/cenário · latência média{" "}
                {formatLatency(metrics.avg_latency_seconds)}
              </CardDescription>
            </div>

            <div className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <input
                type="search"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="Filtrar por ID ou título..."
                aria-label="Filtrar cenários por ID ou título"
                className="w-full rounded-lg border border-hairline bg-canvas py-1.5 pl-8 pr-3 text-xs text-ink placeholder:text-ink-muted focus:border-[#4F46E5] focus:outline-none focus:ring-2 focus:ring-[#4F46E5]/20"
              />
            </div>
          </div>

          {/* Filter Pills: Category + Status */}
          <div className="mt-3 space-y-2">
            <div
              role="group"
              aria-label="Filtrar por categoria"
              className="flex flex-wrap items-center gap-1.5"
            >
              <span className="inline-flex items-center gap-1 pr-1 text-[11px] font-medium text-ink-muted">
                <Filter className="h-3 w-3" />
                Categoria:
              </span>
              <button
                type="button"
                data-testid="eval-filter-cat-ALL"
                aria-pressed={categoryFilter === "ALL"}
                onClick={() => setCategoryFilter("ALL")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                  categoryFilter === "ALL"
                    ? "border-[#4F46E5] bg-[#4F46E5]/10 text-[#4F46E5] dark:border-[#818CF8]/50 dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
                    : "border-hairline bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink",
                )}
              >
                <span>Todas</span>
                <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                  {categoryCounts.ALL}
                </span>
              </button>
              {CATEGORY_ORDER.map((catKey) => {
                const meta = CATEGORY_META[catKey];
                const active = categoryFilter === catKey;
                return (
                  <button
                    key={catKey}
                    type="button"
                    data-testid={`eval-filter-cat-${catKey}`}
                    aria-pressed={active}
                    onClick={() => setCategoryFilter(catKey)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                      active
                        ? "border-[#4F46E5] bg-[#4F46E5]/10 text-[#4F46E5] dark:border-[#818CF8]/50 dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
                        : "border-hairline bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink",
                    )}
                  >
                    <span>{meta.shortLabel}</span>
                    <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                      {categoryCounts[catKey]}
                    </span>
                  </button>
                );
              })}
            </div>

            <div
              role="group"
              aria-label="Filtrar por status"
              className="flex flex-wrap items-center gap-1.5"
            >
              <span className="pr-1 text-[11px] font-medium text-ink-muted">Status:</span>
              {STATUS_FILTERS.map((opt) => {
                const active = statusFilter === opt.key;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    data-testid={`eval-filter-status-${opt.key}`}
                    aria-pressed={active}
                    onClick={() => setStatusFilter(opt.key)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                      active
                        ? "border-[#4F46E5] bg-[#4F46E5]/10 text-[#4F46E5] dark:border-[#818CF8]/50 dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
                        : "border-hairline bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink",
                    )}
                  >
                    <span>{opt.label}</span>
                    <span className="font-mono text-[10px] text-ink-muted tabular-nums">
                      {statusCounts[opt.key]}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </CardHeader>

        {filteredScenarios.length === 0 ? (
          <CardContent className="flex flex-col items-center justify-center py-12 text-center">
            <p className="text-sm font-medium text-ink">
              Nenhum cenário corresponde aos filtros aplicados.
            </p>
            <Button
              variant="outline"
              size="sm"
              className="mt-3"
              onClick={() => {
                setCategoryFilter("ALL");
                setStatusFilter("ALL");
                setSearchQuery("");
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
                  <th className="px-4 py-3">Cenário</th>
                  <th className="px-4 py-3">Categoria</th>
                  <th className="px-4 py-3">Esperado vs Obtido</th>
                  <th className="px-4 py-3 text-right">Tentativas</th>
                  <th className="px-4 py-3 text-right">Tokens</th>
                  <th className="px-4 py-3 text-right">Latência</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {filteredScenarios.map((scenario) => {
                  const catMeta = CATEGORY_META[scenario.category] ?? {
                    label: scenario.category,
                    shortLabel: scenario.category,
                    badgeVariant: "secondary" as const,
                  };
                  return (
                    <tr
                      key={scenario.id}
                      data-testid={`eval-scenario-row-${scenario.id}`}
                      className="transition-colors hover:bg-surface-muted/40"
                    >
                      <td className="px-4 py-3.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-xs font-semibold text-ink">
                            {scenario.id}
                          </span>
                          {scenario.early_exit && (
                            <Badge variant="duplicate" className="px-1.5 py-0 text-[10px]">
                              Early Exit
                            </Badge>
                          )}
                          {scenario.duplicate_of_id && (
                            <span className="rounded border border-hairline bg-surface-muted px-1.5 py-0 font-mono text-[10px] text-ink-secondary">
                              {scenario.duplicate_of_id}
                            </span>
                          )}
                          {scenario.false_positive && (
                            <Badge variant="failed" className="px-1.5 py-0 text-[10px]">
                              Falso Positivo
                            </Badge>
                          )}
                        </div>
                        <p className="mt-1 max-w-md text-xs text-ink-secondary">
                          {normalizeUiCopy(scenario.title)}
                        </p>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5">
                        <Badge variant={catMeta.badgeVariant} className="text-[10.5px]">
                          {catMeta.shortLabel}
                        </Badge>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5">
                        <div className="flex items-center gap-1.5">
                          {scenario.passed ? (
                            <CheckCircle2
                              className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400"
                              aria-label="Aprovado"
                            />
                          ) : (
                            <XCircle
                              className="h-3.5 w-3.5 shrink-0 text-red-600 dark:text-red-400"
                              aria-label="Falhou"
                            />
                          )}
                          <StatusBadge
                            status={toReportStatus(scenario.expected_status)}
                            className="px-2 py-0 text-[10px]"
                          />
                          <span className="font-mono text-[10px] text-ink-muted">-&gt;</span>
                          <StatusBadge
                            status={toReportStatus(scenario.actual_status)}
                            className="px-2 py-0 text-[10px]"
                          />
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-xs text-ink tabular-nums">
                        <div>
                          {scenario.attempt_count}/{scenario.max_attempts}
                        </div>
                        <div className="text-[10px] text-ink-muted">
                          {scenario.browser_sessions_opened} browser(s)
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-xs text-ink tabular-nums">
                        <div>{formatTokens(scenario.total_tokens)}</div>
                        <div className="text-[10px] text-ink-muted">
                          {formatTokens(scenario.input_tokens)} /{" "}
                          {formatTokens(scenario.output_tokens)}
                        </div>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-xs text-ink-secondary tabular-nums">
                        {formatLatency(scenario.latency_seconds)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
