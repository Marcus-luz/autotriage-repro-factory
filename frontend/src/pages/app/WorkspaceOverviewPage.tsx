import {
  Activity,
  CheckCircle2,
  ChevronRight,
  Coins,
  Inbox,
  Plus,
  RefreshCw,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { SeverityBadge, StatusBadge } from "@/components/app/StatusBadge";
import { useTenant } from "@/components/tenant-provider";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { listReports, type ReportListItem } from "@/lib/api";
import { formatDateTime, formatRelativeTime, formatTokens } from "@/lib/format";
import { cn } from "@/lib/utils";

type StatusFilter =
  | "ALL"
  | "CONFIRMED"
  | "DUPLICATE"
  | "NEEDS_HUMAN_TRIAGE"
  | "IN_PROGRESS"
  | "FAILED";

const FILTER_OPTIONS: ReadonlyArray<{ key: StatusFilter; label: string }> = [
  { key: "ALL", label: "Todos" },
  { key: "CONFIRMED", label: "CONFIRMED" },
  { key: "DUPLICATE", label: "DUPLICATE" },
  { key: "NEEDS_HUMAN_TRIAGE", label: "NEEDS_HUMAN_TRIAGE" },
  { key: "IN_PROGRESS", label: "Em andamento" },
  { key: "FAILED", label: "FAILED" },
];

export function WorkspaceOverviewPage() {
  const navigate = useNavigate();
  const { tenantId, activeWorkspace, refreshWorkspaces } = useTenant();

  const [reports, setReports] = useState<ReportListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<StatusFilter>("ALL");

  const loadWorkspaceReports = useCallback(
    async (signal?: AbortSignal, silent = false) => {
      if (!silent) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      try {
        const items = await listReports(tenantId, 100, signal);
        if (signal?.aborted) return;
        setReports(items);
        setError(null);
      } catch (err: unknown) {
        if (signal?.aborted) return;
        setError(err instanceof Error ? err.message : "Falha ao carregar execuções do workspace.");
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [tenantId],
  );

  // Reload immediately whenever active workspace changes.
  useEffect(() => {
    setFilter("ALL");
    const controller = new AbortController();
    void loadWorkspaceReports(controller.signal, false);
    void refreshWorkspaces();
    return () => controller.abort();
  }, [tenantId, loadWorkspaceReports, refreshWorkspaces]);

  // Gentle auto-refresh while at least one execution in this workspace is still running.
  const hasActiveRuns = useMemo(() => reports.some((item) => !item.is_terminal), [reports]);

  useEffect(() => {
    if (!hasActiveRuns) return;
    const controller = new AbortController();
    const timerId = window.setTimeout(() => {
      void loadWorkspaceReports(controller.signal, true);
      void refreshWorkspaces();
    }, 2000);
    return () => {
      controller.abort();
      window.clearTimeout(timerId);
    };
  }, [hasActiveRuns, reports, loadWorkspaceReports, refreshWorkspaces]);

  const kpis = useMemo(() => {
    let confirmed = 0;
    let duplicates = 0;
    let inProgress = 0;
    let inputTokens = 0;
    let outputTokens = 0;
    let totalTokens = 0;

    for (const item of reports) {
      if (item.status === "CONFIRMED") confirmed += 1;
      if (item.status === "DUPLICATE") duplicates += 1;
      if (!item.is_terminal) inProgress += 1;
      inputTokens += item.input_tokens;
      outputTokens += item.output_tokens;
      totalTokens += item.total_tokens;
    }

    return {
      total: reports.length,
      confirmed,
      duplicates,
      inProgress,
      inputTokens,
      outputTokens,
      totalTokens,
    };
  }, [reports]);

  const filterCounts = useMemo<Record<StatusFilter, number>>(() => {
    const counts: Record<StatusFilter, number> = {
      ALL: reports.length,
      CONFIRMED: 0,
      DUPLICATE: 0,
      NEEDS_HUMAN_TRIAGE: 0,
      IN_PROGRESS: 0,
      FAILED: 0,
    };
    for (const item of reports) {
      if (!item.is_terminal) {
        counts.IN_PROGRESS += 1;
      } else if (item.status === "CONFIRMED") {
        counts.CONFIRMED += 1;
      } else if (item.status === "DUPLICATE") {
        counts.DUPLICATE += 1;
      } else if (item.status === "NEEDS_HUMAN_TRIAGE") {
        counts.NEEDS_HUMAN_TRIAGE += 1;
      } else if (item.status === "FAILED") {
        counts.FAILED += 1;
      }
    }
    return counts;
  }, [reports]);

  const filteredReports = useMemo(() => {
    if (filter === "ALL") return reports;
    if (filter === "IN_PROGRESS") return reports.filter((item) => !item.is_terminal);
    return reports.filter((item) => item.status === filter);
  }, [reports, filter]);

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
      {/* Workspace Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
              Workspace Overview
            </span>
            <Badge variant="outline" className="font-mono text-[10.5px]">
              {activeWorkspace.plan} · {activeWorkspace.isolation_model}
            </Badge>
            <span className="font-mono text-[11px] text-ink-muted">
              tenant: {activeWorkspace.tenant_id}
            </span>
          </div>
          <h1 className="mt-1.5 truncate text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            {activeWorkspace.name}
          </h1>
          <p className="mt-1 text-sm text-ink-secondary">{activeWorkspace.description}</p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadWorkspaceReports(undefined, true)}
            disabled={loading || refreshing}
            aria-label="Atualizar lista de execuções"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            Atualizar
          </Button>
          <Link to="/app/new" className={buttonVariants({ size: "default" })}>
            <Plus className="h-4 w-4" />
            Nova Investigação
          </Link>
        </div>
      </div>

      {/* Error Alert */}
      {error && (
        <Card className="mt-6 border-red-500/30 bg-red-500/5">
          <CardContent className="pt-6 text-xs text-red-700 dark:text-red-300">
            Não foi possível sincronizar as execuções deste workspace: {error}
          </CardContent>
        </Card>
      )}

      {/* 4 Workspace KPI Cards */}
      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Total de Execuções</span>
              <Activity className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
            </div>
            <p
              data-testid="kpi-total-runs"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {kpis.total}
            </p>
            <p className="mt-1 text-xs text-ink-muted">
              {kpis.inProgress > 0
                ? `${kpis.inProgress} em execução agora`
                : "Isoladas por X-Tenant-ID"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Bugs Confirmados</span>
              <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            </div>
            <p
              data-testid="kpi-confirmed-runs"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-emerald-600 dark:text-emerald-400 tabular-nums sm:text-3xl"
            >
              {kpis.confirmed}
            </p>
            <p className="mt-1 text-xs text-ink-muted">Com teste Playwright reproduzível</p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Duplicatas Barradas</span>
              <Zap className="h-4 w-4 text-violet-600 dark:text-violet-400" />
            </div>
            <p
              data-testid="kpi-duplicate-runs"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {kpis.duplicates}
            </p>
            <p className="mt-1 text-xs text-ink-muted">Early Exit sem abrir navegador</p>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="pt-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">Tokens Consumidos</span>
              <Coins className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
            </div>
            <p
              data-testid="kpi-total-tokens"
              className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-ink tabular-nums sm:text-3xl"
            >
              {formatTokens(kpis.totalTokens)}
            </p>
            <p className="mt-1 font-mono text-[11px] text-ink-muted tabular-nums">
              In {formatTokens(kpis.inputTokens)} · Out {formatTokens(kpis.outputTokens)}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Quick Status Filters */}
      <div
        role="group"
        aria-label="Filtrar execuções por status"
        className="mt-6 flex flex-wrap items-center gap-1.5"
      >
        {FILTER_OPTIONS.map((opt) => {
          const active = filter === opt.key;
          return (
            <button
              key={opt.key}
              type="button"
              onClick={() => setFilter(opt.key)}
              aria-pressed={active}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                active
                  ? "border-[#4F46E5] bg-[#4F46E5]/10 text-[#4F46E5] dark:border-[#818CF8]/50 dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
                  : "border-hairline bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink",
              )}
            >
              <span>{opt.label}</span>
              <span className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10.5px] text-ink-muted tabular-nums">
                {filterCounts[opt.key]}
              </span>
            </button>
          );
        })}
      </div>

      {/* Recent Executions Table or Empty State */}
      <div className="mt-4">
        {loading ? (
          <Card>
            <CardContent className="py-12 text-center text-sm text-ink-secondary">
              Carregando investigações do workspace...
            </CardContent>
          </Card>
        ) : reports.length === 0 ? (
          <Card data-testid="workspace-empty-state">
            <CardContent className="flex flex-col items-center justify-center px-6 py-14 text-center">
              <span className="inline-flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-surface-muted text-[#4F46E5] dark:text-[#818CF8]">
                <Inbox className="h-5 w-5" />
              </span>
              <h2 className="mt-4 text-base font-semibold text-ink">
                Nenhuma investigação registrada neste workspace
              </h2>
              <p className="mt-1.5 max-w-md text-sm leading-relaxed text-ink-secondary">
                Inicie uma investigação usando um dos cenários canônicos ou envie um relato livre
                para gerar evidências reproduzíveis isoladas em {activeWorkspace.name}.
              </p>
              <Link to="/app/new" className={cn(buttonVariants({ size: "default" }), "mt-5")}>
                <Plus className="h-4 w-4" />
                Iniciar Primeira Investigação
              </Link>
            </CardContent>
          </Card>
        ) : filteredReports.length === 0 ? (
          <Card>
            <CardContent className="flex flex-col items-center justify-center py-12 text-center">
              <p className="text-sm font-medium text-ink">
                Nenhuma execução corresponde ao filtro selecionado.
              </p>
              <Button variant="outline" size="sm" className="mt-3" onClick={() => setFilter("ALL")}>
                Mostrar todas as execuções
              </Button>
            </CardContent>
          </Card>
        ) : (
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-hairline bg-surface-muted/40 text-[11px] font-medium uppercase tracking-wider text-ink-muted">
                    <th className="px-4 py-3">ID</th>
                    <th className="px-4 py-3">Relato</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3 text-right">Tentativas</th>
                    <th className="px-4 py-3 text-right">Tokens</th>
                    <th className="px-4 py-3 text-right">Atualizado</th>
                    <th className="w-8 px-2 py-3" aria-label="Abrir detalhes" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline">
                  {filteredReports.map((item) => (
                    <tr
                      key={item.report_id}
                      role="link"
                      tabIndex={0}
                      data-testid={`report-row-${item.report_id}`}
                      onClick={() => navigate(`/app/runs/${item.report_id}`)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          navigate(`/app/runs/${item.report_id}`);
                        }
                      }}
                      className="group cursor-pointer transition-colors hover:bg-surface-muted/60 focus-visible:bg-surface-muted/60 focus-visible:outline-none"
                    >
                      <td className="whitespace-nowrap px-4 py-3.5 font-mono text-xs font-medium text-ink">
                        {item.report_id}
                      </td>
                      <td className="max-w-md px-4 py-3.5">
                        <div className="flex items-center gap-2">
                          <SeverityBadge severity={item.severity} className="shrink-0" />
                          <span className="line-clamp-1 text-xs text-ink">{item.raw_report}</span>
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5">
                        <StatusBadge status={item.status} />
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-xs text-ink-secondary tabular-nums">
                        {item.attempt_count}/{item.max_attempts}
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right font-mono text-xs text-ink-secondary tabular-nums">
                        {formatTokens(item.total_tokens)}
                      </td>
                      <td
                        className="whitespace-nowrap px-4 py-3.5 text-right text-xs text-ink-muted"
                        title={formatDateTime(item.updated_at)}
                      >
                        {formatRelativeTime(item.updated_at)}
                      </td>
                      <td className="px-2 py-3.5 text-right text-ink-muted">
                        <ChevronRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:text-ink" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
