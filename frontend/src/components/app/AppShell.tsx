import {
  ArrowUpLeft,
  BarChart3,
  Building2,
  Check,
  ChevronsUpDown,
  LayoutDashboard,
  Menu,
  Moon,
  Plus,
  PlusCircle,
  ShieldCheck,
  Sun,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useSearchParams } from "react-router-dom";
import { BrandMark } from "@/components/landing/Navbar";
import { sanitizeTenantSlug, useTenant } from "@/components/tenant-provider";
import { useTheme } from "@/components/theme-provider";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { fetchHealth, type HealthResponse, type WorkspacePlan } from "@/lib/api";
import { cn } from "@/lib/utils";

function planBadgeVariant(plan: WorkspacePlan): "indigo" | "secondary" | "outline" {
  if (plan === "Enterprise") return "indigo";
  if (plan === "Pro") return "secondary";
  return "outline";
}

export function AppShell() {
  const { theme, toggleTheme } = useTheme();
  const { tenantId, setTenantId, workspaces, activeWorkspace } = useTenant();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();

  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthOnline, setHealthOnline] = useState<boolean | null>(null);

  const switcherRef = useRef<HTMLDivElement | null>(null);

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

  // Poll /health every 15s for sidebar live operational telemetry.
  useEffect(() => {
    let active = true;
    let timerId: number | undefined;
    let currentController: AbortController | null = null;

    async function loadHealth() {
      currentController?.abort();
      const controller = new AbortController();
      currentController = controller;
      try {
        const data = await fetchHealth(controller.signal);
        if (!active || controller.signal.aborted) return;
        setHealth(data);
        setHealthOnline(true);
      } catch {
        if (!active || controller.signal.aborted) return;
        setHealthOnline(false);
      } finally {
        if (active) {
          timerId = window.setTimeout(() => {
            void loadHealth();
          }, 15000);
        }
      }
    }

    void loadHealth();

    return () => {
      active = false;
      currentController?.abort();
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
    };
  }, []);

  const navLinkClass = ({ isActive }: { isActive: boolean }) =>
    cn(
      "flex items-center justify-between gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
      isActive
        ? "bg-[#4F46E5]/10 text-[#4F46E5] dark:bg-[#4F46E5]/20 dark:text-[#A5B4FC]"
        : "text-ink-secondary hover:bg-surface-muted hover:text-ink",
    );

  const renderSidebarContent = () => (
    <div className="flex h-full flex-col justify-between">
      <div className="space-y-5 p-4">
        {/* Brand Top Bar */}
        <div className="flex items-center justify-between px-1">
          <Link to="/app" className="inline-flex items-center gap-2 text-ink">
            <BrandMark className="h-6 w-6" />
            <span className="text-sm font-semibold tracking-tight">AutoTriage</span>
            <span className="rounded border border-hairline bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] font-medium text-ink-secondary">
              SaaS
            </span>
          </Link>
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8 lg:hidden"
            onClick={() => setMobileDrawerOpen(false)}
            aria-label="Fechar menu lateral"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        {/* Workspace Switcher */}
        <div ref={switcherRef} className="relative">
          <button
            type="button"
            data-testid="workspace-switcher-trigger"
            aria-haspopup="listbox"
            aria-expanded={switcherOpen}
            onClick={() => setSwitcherOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 rounded-xl border border-hairline bg-canvas/70 px-3 py-2.5 text-left transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#4F46E5]/50 cursor-pointer"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-surface text-[#4F46E5] dark:text-[#818CF8]">
                <Building2 className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold text-ink">{activeWorkspace.name}</p>
                <div className="mt-0.5 flex items-center gap-1.5">
                  <Badge
                    variant={planBadgeVariant(activeWorkspace.plan)}
                    className="px-1.5 py-0 text-[10px]"
                  >
                    {activeWorkspace.plan}
                  </Badge>
                  <span className="font-mono text-[10px] text-ink-muted">
                    {activeWorkspace.isolation_model}
                  </span>
                </div>
              </div>
            </div>
            <ChevronsUpDown className="h-4 w-4 shrink-0 text-ink-muted" />
          </button>

          {switcherOpen && (
            <div
              role="listbox"
              aria-label="Selecionar workspace"
              className="absolute left-0 right-0 top-full z-50 mt-1.5 overflow-hidden rounded-xl border border-hairline bg-surface p-1.5 shadow-lg"
            >
              <p className="px-2.5 py-1.5 font-mono text-[10px] font-medium uppercase tracking-wider text-ink-muted">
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
                          ? "bg-[#4F46E5]/10 text-ink dark:bg-[#4F46E5]/20"
                          : "hover:bg-surface-muted text-ink-secondary",
                      )}
                    >
                      <div className="min-w-0">
                        <p className="truncate text-xs font-medium text-ink">{ws.name}</p>
                        <div className="mt-0.5 flex items-center gap-1.5">
                          <span className="font-mono text-[10px] text-ink-muted">
                            {ws.tenant_id}
                          </span>
                          <span className="text-ink-muted">·</span>
                          <span className="font-mono text-[10px] text-ink-secondary">
                            {ws.plan} ({ws.isolation_model})
                          </span>
                        </div>
                      </div>
                      {selected && (
                        <Check className="h-3.5 w-3.5 shrink-0 text-[#4F46E5] dark:text-[#818CF8]" />
                      )}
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
            <p className="px-3 pb-1 font-mono text-[10px] font-medium uppercase tracking-wider text-ink-muted">
              Application Plane
            </p>
            <NavLink to="/app" end className={navLinkClass}>
              <span className="inline-flex items-center gap-2.5">
                <LayoutDashboard className="h-4 w-4 shrink-0" />
                Overview
              </span>
            </NavLink>
            <NavLink to="/app/new" className={navLinkClass}>
              <span className="inline-flex items-center gap-2.5">
                <PlusCircle className="h-4 w-4 shrink-0" />
                Nova Investigação
              </span>
            </NavLink>
          </div>

          <div className="space-y-1">
            <p className="px-3 pb-1 font-mono text-[10px] font-medium uppercase tracking-wider text-ink-muted">
              Control Plane
            </p>
            <NavLink to="/app/evals" className={navLinkClass}>
              <span className="inline-flex items-center gap-2.5">
                <BarChart3 className="h-4 w-4 shrink-0" />
                Benchmarks
              </span>
              <span className="rounded border border-hairline bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                Etapa 3
              </span>
            </NavLink>
            <NavLink to="/app/governance" className={navLinkClass}>
              <span className="inline-flex items-center gap-2.5">
                <ShieldCheck className="h-4 w-4 shrink-0" />
                Governança
              </span>
              <span className="rounded border border-hairline bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                Etapa 3
              </span>
            </NavLink>
          </div>

          <div className="border-t border-hairline pt-3">
            <Link
              to="/"
              className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink"
            >
              <ArrowUpLeft className="h-3.5 w-3.5 shrink-0" />
              Voltar para Landing
            </Link>
          </div>
        </nav>
      </div>

      {/* Live /health Footer & Theme Toggle */}
      <div className="border-t border-hairline p-4 space-y-3">
        <div className="rounded-lg border border-hairline bg-canvas/70 px-3 py-2.5 space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-ink">
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  healthOnline === true
                    ? "bg-emerald-500"
                    : healthOnline === false
                      ? "bg-amber-500"
                      : "bg-zinc-400",
                )}
                aria-hidden="true"
              />
              {healthOnline === false ? "API Offline" : "API Online"}
            </span>
            <span className="font-mono text-[10.5px] text-ink-secondary tabular-nums">
              Hard Limit &le; {health?.max_repro_attempts ?? 4}
            </span>
          </div>
          <p className="font-mono text-[10.5px] text-ink-muted tabular-nums">
            Ativos: {health?.active_jobs ?? 0} · Fila: {health?.queued_jobs ?? 0}
          </p>
        </div>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Ativar modo claro" : "Ativar modo escuro"}
          className="flex w-full items-center justify-between rounded-lg border border-hairline bg-surface px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink cursor-pointer"
        >
          <span className="inline-flex items-center gap-2">
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {theme === "dark" ? "Modo Claro" : "Modo Escuro"}
          </span>
          <span className="font-mono text-[10px] uppercase text-ink-muted">{theme}</span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen overflow-x-clip bg-canvas text-ink">
      {/* Desktop Fixed Sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:flex lg:w-64 lg:flex-col lg:border-r lg:border-hairline lg:bg-surface">
        {renderSidebarContent()}
      </aside>

      {/* Mobile Top Bar */}
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-hairline bg-surface/90 px-4 backdrop-blur-md lg:hidden">
        <div className="flex min-w-0 items-center gap-2.5">
          <Button
            variant="outline"
            size="icon"
            className="h-8 w-8 shrink-0"
            onClick={() => setMobileDrawerOpen(true)}
            aria-label="Abrir menu lateral"
          >
            <Menu className="h-4 w-4" />
          </Button>
          <div className="min-w-0">
            <p className="truncate text-xs font-semibold text-ink">{activeWorkspace.name}</p>
            <p className="font-mono text-[10px] text-ink-muted">
              {activeWorkspace.plan} · {activeWorkspace.isolation_model}
            </p>
          </div>
        </div>

        <Link
          to="/app/new"
          className={cn(buttonVariants({ size: "sm" }), "h-8 shrink-0 px-2.5 text-xs")}
        >
          <Plus className="h-3.5 w-3.5" />
          Nova
        </Link>
      </header>

      {/* Mobile Collapsible Drawer */}
      {mobileDrawerOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-black/50 backdrop-blur-xs"
            onClick={() => setMobileDrawerOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 flex w-72 max-w-[85vw] flex-col border-r border-hairline bg-surface">
            {renderSidebarContent()}
          </aside>
        </div>
      )}

      {/* Main Application Plane Content */}
      <div className="flex min-h-screen flex-col lg:pl-64">
        <main className="flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
