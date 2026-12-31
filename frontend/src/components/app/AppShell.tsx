import {
  ArrowUpLeft,
  BarChart3,
  Building2,
  Check,
  ChevronsUpDown,
  Cloud,
  LayoutDashboard,
  Loader2,
  Menu,
  Moon,
  Plus,
  PlusCircle,
  RefreshCw,
  Server,
  ShieldCheck,
  Sun,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useSearchParams } from "react-router-dom";
import { AutoTriageLogo } from "@/components/brand/AutoTriageLogo";
import { sanitizeTenantSlug, useTenant } from "@/components/tenant-provider";
import { useTheme } from "@/components/theme-provider";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { fetchHealth, type HealthResponse, type WorkspacePlan } from "@/lib/api";
import { cn } from "@/lib/utils";

const COLD_START_SLOW_THRESHOLD_MS = 2500;
const INITIAL_HEALTH_TIMEOUT_MS = 8000;
const COLD_START_RETRY_DELAY_MS = 3000;
const STEADY_HEALTH_POLL_MS = 15000;

function darkPlanPillClass(plan: WorkspacePlan): string {
  if (plan === "Enterprise") {
    return "border-[#0D9488]/40 bg-[#0D9488]/20 text-[#5EEAD4]";
  }
  if (plan === "Pro") {
    return "border-zinc-700 bg-zinc-800 text-zinc-200";
  }
  return "border-zinc-700/80 bg-zinc-900 text-zinc-300";
}

export function AppShell() {
  const { theme, toggleTheme } = useTheme();
  const { tenantId, setTenantId, workspaces, activeWorkspace, refreshWorkspaces } = useTenant();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();

  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthOnline, setHealthOnline] = useState<boolean | null>(null);
  const [coldStartActive, setColdStartActive] = useState(false);
  const [coldStartAttempt, setColdStartAttempt] = useState(0);
  const [connectionReadyKey, setConnectionReadyKey] = useState(0);

  const switcherRef = useRef<HTMLDivElement | null>(null);
  const hasConnectedOnceRef = useRef(false);
  const coldStartActiveRef = useRef(false);
  const triggerHealthRetryRef = useRef<(() => void) | null>(null);

  // Sync optional ?tenant=<slug> query parameter from Landing Page links into TenantProvider.
  useEffect(() => {
    const queryTenant = searchParams.get("tenant");
    if (!queryTenant) return;
    const sanitized = sanitizeTenantSlug(queryTenant);
    if (sanitized !== tenantId) {
      setTenantId(sanitized);
    }
    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete("tenant");
    setSearchParams(nextParams, { replace: true });
  }, [searchParams, setSearchParams, setTenantId, tenantId]);

  // Close mobile drawer on route navigation.
  useEffect(() => {
    setMobileDrawerOpen(false);
    setSwitcherOpen(false);
  }, [location.pathname]);

  // Close workspace switcher when clicking outside or pressing Escape.
  useEffect(() => {
    if (!switcherOpen) return;

    function handlePointerDown(event: MouseEvent) {
      if (switcherRef.current && !switcherRef.current.contains(event.target as Node)) {
        setSwitcherOpen(false);
      }
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setSwitcherOpen(false);
      }
    }

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [switcherOpen]);

  // Poll /health with initial cold-start detection, auto-retry, and steady 15s telemetry.
  useEffect(() => {
    let active = true;
    let pollTimerId: number | undefined;
    let slowTimerId: number | undefined;
    let timeoutTimerId: number | undefined;
    let currentController: AbortController | null = null;

    function clearTimers() {
      if (pollTimerId !== undefined) {
        window.clearTimeout(pollTimerId);
        pollTimerId = undefined;
      }
      if (slowTimerId !== undefined) {
        window.clearTimeout(slowTimerId);
        slowTimerId = undefined;
      }
      if (timeoutTimerId !== undefined) {
        window.clearTimeout(timeoutTimerId);
        timeoutTimerId = undefined;
      }
    }

    async function loadHealth() {
      clearTimers();
      currentController?.abort();
      const controller = new AbortController();
      currentController = controller;

      const isInitialAttempt = !hasConnectedOnceRef.current;
      let timedOut = false;

      if (isInitialAttempt) {
        slowTimerId = window.setTimeout(() => {
          if (!active || hasConnectedOnceRef.current) return;
          coldStartActiveRef.current = true;
          setColdStartActive(true);
        }, COLD_START_SLOW_THRESHOLD_MS);

        timeoutTimerId = window.setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, INITIAL_HEALTH_TIMEOUT_MS);
      }

      try {
        const data = await fetchHealth(controller.signal);
        if (!active || controller.signal.aborted) return;

        const recoveredFromColdStart = !hasConnectedOnceRef.current && coldStartActiveRef.current;
        hasConnectedOnceRef.current = true;
        coldStartActiveRef.current = false;

        setHealth(data);
        setHealthOnline(true);
        setColdStartActive(false);

        if (recoveredFromColdStart) {
          void refreshWorkspaces();
          setConnectionReadyKey((prev) => prev + 1);
        }

        pollTimerId = window.setTimeout(() => {
          void loadHealth();
        }, STEADY_HEALTH_POLL_MS);
      } catch {
        if (!active) return;
        if (controller.signal.aborted && !timedOut) return;

        setHealthOnline(false);
        if (!hasConnectedOnceRef.current) {
          coldStartActiveRef.current = true;
          setColdStartActive(true);
          setColdStartAttempt((prev) => prev + 1);
          pollTimerId = window.setTimeout(() => {
            void loadHealth();
          }, COLD_START_RETRY_DELAY_MS);
        } else {
          pollTimerId = window.setTimeout(() => {
            void loadHealth();
          }, STEADY_HEALTH_POLL_MS);
        }
      } finally {
        if (slowTimerId !== undefined) {
          window.clearTimeout(slowTimerId);
          slowTimerId = undefined;
        }
        if (timeoutTimerId !== undefined) {
          window.clearTimeout(timeoutTimerId);
          timeoutTimerId = undefined;
        }
      }
    }

    triggerHealthRetryRef.current = () => {
      void loadHealth();
    };
    void loadHealth();

    return () => {
      active = false;
      triggerHealthRetryRef.current = null;
      currentController?.abort();
      clearTimers();
    };
  }, [refreshWorkspaces]);

  const navLinkClass = ({ isActive }: { isActive: boolean }) =>
    cn(
      "relative flex items-center justify-between gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/60",
      isActive
        ? "bg-[#0D9488]/16 text-[#5EEAD4] font-semibold before:absolute before:left-0 before:top-1.5 before:bottom-1.5 before:w-[3px] before:rounded-r-full before:bg-[#0D9488]"
        : "text-zinc-300 hover:bg-zinc-900 hover:text-zinc-50",
    );

  const renderSidebarContent = () => (
    <div className="flex h-full flex-col justify-between bg-[#09090B] text-zinc-100">
      <div className="space-y-5 p-4">
        {/* Brand Top Bar (Obsidian Deep Dark Variant) */}
        <div className="flex items-center justify-between gap-2 px-1">
          <Link
            to="/app"
            aria-label="AutoTriage Repro Factory"
            className="inline-flex min-w-0 items-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/60"
          >
            <AutoTriageLogo
              variant="full"
              size="md"
              tone="dark"
              showBadge
              badgeLabel="REPRO FACTORY"
              compactBadge
            />
          </Link>
          <button
            type="button"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/60 lg:hidden cursor-pointer"
            onClick={() => setMobileDrawerOpen(false)}
            aria-label="Fechar menu lateral"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* High-Contrast Dark Workspace Switcher (WCAG AA) */}
        <div ref={switcherRef} className="relative">
          <button
            type="button"
            data-testid="workspace-switcher-trigger"
            aria-haspopup="listbox"
            aria-expanded={switcherOpen}
            onClick={() => setSwitcherOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 rounded-xl border border-zinc-800 bg-[#111113] px-3 py-2.5 text-left transition-colors hover:border-zinc-700 hover:bg-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/60 cursor-pointer"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#0D9488]/35 bg-[#0D9488]/15 text-[#2DD4BF]">
                <Building2 className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold text-zinc-50">{activeWorkspace.name}</p>
                <div className="mt-1 flex items-center gap-1.5">
                  <span
                    className={cn(
                      "inline-flex items-center rounded-full border px-1.5 py-0.5 text-[10px] font-medium leading-none",
                      darkPlanPillClass(activeWorkspace.plan),
                    )}
                  >
                    {activeWorkspace.plan}
                  </span>
                  <span className="font-mono text-[10px] text-zinc-400">
                    {activeWorkspace.isolation_model}
                  </span>
                </div>
              </div>
            </div>
            <ChevronsUpDown className="h-4 w-4 shrink-0 text-zinc-400" />
          </button>

          {switcherOpen && (
            <div
              role="listbox"
              aria-label="Selecionar workspace"
              className="absolute left-0 right-0 top-full z-50 mt-1.5 overflow-hidden rounded-xl border border-zinc-800 bg-[#111113] p-1.5 shadow-2xl shadow-black/50"
            >
              <p className="px-2.5 py-1.5 font-mono text-[10px] font-medium uppercase tracking-wider text-zinc-400">
                Workspaces Disponíveis
              </p>
              <div className="space-y-0.5">
                {workspaces.map((ws) => {
                  const selected = ws.tenant_id === tenantId;
                  return (
                    <button
                      key={ws.tenant_id}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      data-testid={`workspace-option-${ws.tenant_id}`}
                      onClick={() => {
                        setTenantId(ws.tenant_id);
                        setSwitcherOpen(false);
                        setMobileDrawerOpen(false);
                      }}
                      className={cn(
                        "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer",
                        selected
                          ? "bg-[#0D9488]/20 text-zinc-50"
                          : "text-zinc-300 hover:bg-zinc-800/80 hover:text-zinc-50",
                      )}
                    >
                      <div className="min-w-0">
                        <p className="truncate text-xs font-medium text-zinc-50">{ws.name}</p>
                        <div className="mt-0.5 flex items-center gap-1.5">
                          <span className="font-mono text-[10px] text-zinc-400">
                            {ws.tenant_id}
                          </span>
                          <span className="text-zinc-600">·</span>
                          <span className="font-mono text-[10px] text-zinc-300">
                            {ws.plan} ({ws.isolation_model})
                          </span>
                        </div>
                      </div>
                      {selected && <Check className="h-3.5 w-3.5 shrink-0 text-[#2DD4BF]" />}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Navigation Links */}
        <nav aria-label="Navegação do Application Plane" className="space-y-5">
          <div className="space-y-1">
            <p className="px-3 pb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
              Application Plane
            </p>
            <NavLink to="/app" end className={navLinkClass}>
              {({ isActive }) => (
                <span className="inline-flex items-center gap-2.5">
                  <LayoutDashboard
                    className={cn("h-4 w-4 shrink-0", isActive ? "text-[#2DD4BF]" : "text-zinc-400")}
                  />
                  Overview
                </span>
              )}
            </NavLink>
            <NavLink to="/app/new" className={navLinkClass}>
              {({ isActive }) => (
                <span className="inline-flex items-center gap-2.5">
                  <PlusCircle
                    className={cn("h-4 w-4 shrink-0", isActive ? "text-[#2DD4BF]" : "text-zinc-400")}
                  />
                  Nova Investigação
                </span>
              )}
            </NavLink>
          </div>

          <div className="space-y-1">
            <p className="px-3 pb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
              Control Plane
            </p>
            <NavLink to="/app/evals" className={navLinkClass}>
              {({ isActive }) => (
                <span className="inline-flex items-center gap-2.5">
                  <BarChart3
                    className={cn("h-4 w-4 shrink-0", isActive ? "text-[#2DD4BF]" : "text-zinc-400")}
                  />
                  Benchmarks
                </span>
              )}
            </NavLink>
            <NavLink to="/app/governance" className={navLinkClass}>
              {({ isActive }) => (
                <span className="inline-flex items-center gap-2.5">
                  <ShieldCheck
                    className={cn("h-4 w-4 shrink-0", isActive ? "text-[#2DD4BF]" : "text-zinc-400")}
                  />
                  Governança
                </span>
              )}
            </NavLink>
          </div>

          <div className="border-t border-zinc-800/90 pt-3">
            <Link
              to="/"
              className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100"
            >
              <ArrowUpLeft className="h-3.5 w-3.5 shrink-0" />
              Voltar para Landing
            </Link>
          </div>
        </nav>
      </div>

      {/* Live /health Footer & Theme Toggle */}
      <div className="space-y-3 border-t border-zinc-800/90 p-4">
        <div className="space-y-1.5 rounded-lg border border-zinc-800 bg-[#111113] px-3 py-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-100">
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  healthOnline === true
                    ? "bg-emerald-500"
                    : healthOnline === false
                      ? "bg-amber-500"
                      : "bg-zinc-500",
                )}
                aria-hidden="true"
              />
              {healthOnline === false ? "API Offline" : "API Online"}
            </span>
            <span className="font-mono text-[10.5px] text-zinc-300 tabular-nums">
              Hard Limit &le; {health?.max_repro_attempts ?? 4}
            </span>
          </div>
          <p className="font-mono text-[10.5px] text-zinc-400 tabular-nums">
            Ativos: {health?.active_jobs ?? 0} · Fila: {health?.queued_jobs ?? 0}
          </p>
        </div>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Ativar modo claro" : "Ativar modo escuro"}
          className="flex w-full items-center justify-between rounded-lg border border-zinc-800 bg-[#111113] px-3 py-2 text-xs font-medium text-zinc-300 transition-colors hover:border-zinc-700 hover:bg-zinc-900 hover:text-zinc-50 cursor-pointer"
        >
          <span className="inline-flex items-center gap-2">
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {theme === "dark" ? "Modo Claro" : "Modo Escuro"}
          </span>
          <span className="font-mono text-[10px] uppercase text-zinc-400">{theme}</span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen overflow-x-clip bg-canvas text-ink lg:bg-[linear-gradient(to_right,#09090B_16rem,var(--bg-canvas)_16rem)]">
      {/* Desktop Fixed Permanent Obsidian Deep Sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:flex lg:w-64 lg:flex-col lg:border-r lg:border-zinc-800/90 lg:bg-[#09090B]">
        {renderSidebarContent()}
      </aside>

      {/* Mobile Top Bar (Obsidian Deep) */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-zinc-800 bg-[#09090B]/95 px-4 text-zinc-50 backdrop-blur-md lg:hidden">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-zinc-800 bg-[#111113] text-zinc-200 transition-colors hover:bg-zinc-900 cursor-pointer"
            onClick={() => setMobileDrawerOpen(true)}
            aria-label="Abrir menu lateral"
          >
            <Menu className="h-4 w-4" />
          </button>
          <Link
            to="/app"
            aria-label="AutoTriage"
            className="inline-flex shrink-0 items-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/60"
          >
            <AutoTriageLogo variant="mark" size="md" tone="dark" />
          </Link>
          <div className="min-w-0">
            <p className="truncate text-xs font-semibold text-zinc-50">{activeWorkspace.name}</p>
            <p className="truncate font-mono text-[10px] text-zinc-400">
              {activeWorkspace.plan} · {activeWorkspace.isolation_model}
            </p>
          </div>
        </div>

        <Link
          to="/app/new"
          className={cn(
            buttonVariants({ variant: "brand", size: "sm" }),
            "h-8 shrink-0 px-2.5 text-xs",
          )}
        >
          <Plus className="h-3.5 w-3.5" />
          Nova
        </Link>
      </header>

      {/* Mobile Collapsible Obsidian Drawer */}
      {mobileDrawerOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-black/60 backdrop-blur-xs"
            onClick={() => setMobileDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 flex w-72 max-w-[85vw] flex-col border-r border-zinc-800 bg-[#09090B]">
            {renderSidebarContent()}
          </aside>
        </div>
      )}

      {/* Main Application Plane Content (#F8FAFC Light / #111113 Dark) */}
      <div className="flex min-h-screen flex-col lg:pl-64">
        {health && (
          <div
            data-testid="execution-mode-banner"
            data-execution-mode={health.execution_mode ?? "live_sandbox"}
            className="border-b border-hairline bg-surface/85 px-4 py-2 text-xs backdrop-blur-xs sm:px-6 lg:px-8"
          >
            <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {health.execution_mode === "cloud_demo" ? (
                  <>
                    <Cloud className="h-3.5 w-3.5 shrink-0 text-[#0D9488] dark:text-[#2DD4BF]" />
                    <span className="font-medium text-ink">
                      Cloud Demo Sandbox (Execução Determinística)
                    </span>
                  </>
                ) : (
                  <>
                    <Server className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                    <span className="font-medium text-ink">Live Sandbox (Chromium + LLM)</span>
                  </>
                )}
              </div>
              <span className="hidden font-mono text-[11px] text-ink-muted sm:inline">
                {health.execution_mode === "cloud_demo"
                  ? "Execução instantânea sem chaves LLM · Banco efêmero de demonstração"
                  : "Playwright MCP + Free Tier (Groq / Gemini Flash)"}
              </span>
            </div>
          </div>
        )}

        <main className="flex-1">
          {coldStartActive && health === null ? (
            <div className="mx-auto max-w-2xl px-4 py-16 sm:px-6">
              <Card data-testid="cold-start-banner">
                <CardContent className="flex flex-col items-center justify-center px-6 py-14 text-center">
                  <span className="inline-flex h-12 w-12 items-center justify-center rounded-xl border border-[#0D9488]/30 bg-[#0D9488]/10 text-[#0D9488] dark:text-[#2DD4BF]">
                    <Loader2 className="h-6 w-6 animate-spin" />
                  </span>
                  <h1 className="mt-4 text-base font-semibold text-ink sm:text-lg">
                    Iniciando ambiente sandbox na nuvem, aguarde alguns segundos...
                  </h1>
                  <p className="mt-2 max-w-md text-xs leading-relaxed text-ink-secondary sm:text-sm">
                    O backend gratuito hiberna após inatividade e costuma despertar em 20 a 40
                    segundos. A reconexão automática está em andamento.
                  </p>
                  <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
                    {coldStartAttempt > 0 && (
                      <span className="rounded-md border border-hairline bg-surface-muted px-2.5 py-1 font-mono text-[11px] text-ink-secondary tabular-nums">
                        Tentativa de reconexão #{coldStartAttempt}
                      </span>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => triggerHealthRetryRef.current?.()}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      Tentar agora
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </div>
          ) : (
            <Outlet key={connectionReadyKey} />
          )}
        </main>
      </div>
    </div>
  );
}
