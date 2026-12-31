import { ArrowLeft, Building2, CheckCircle2, ExternalLink, Layers, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BrandMark } from "@/components/landing/Navbar";
import { useTheme } from "@/components/theme-provider";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  fetchHealth,
  fetchWorkspaces,
  type HealthResponse,
  type WorkspaceSummary,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export function WorkspacePlaceholderPage() {
  const { theme, toggleTheme } = useTheme();
  const [searchParams] = useSearchParams();
  const selectedTenant = searchParams.get("tenant") ?? "default";

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([fetchHealth(controller.signal), fetchWorkspaces(controller.signal)])
      .then(([healthData, workspaceData]) => {
        setHealth(healthData);
        setWorkspaces(workspaceData);
        setError(null);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "API indisponível.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, []);

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <header className="sticky top-0 z-40 border-b border-hairline bg-canvas/90 backdrop-blur-md">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <Link to="/" className="inline-flex items-center gap-2 text-ink">
              <BrandMark />
              <span className="text-sm font-semibold tracking-tight">AutoTriage</span>
            </Link>
            <Badge variant="indigo" className="font-mono text-[11px]">
              Application Plane · Etapa 2
            </Badge>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="icon"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Ativar modo claro" : "Ativar modo escuro"}
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
            <Link to="/" className={buttonVariants({ variant: "outline", size: "sm" })}>
              <ArrowLeft className="h-3.5 w-3.5" />
              Voltar à Landing
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-12 sm:px-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
              Workspace Demo · Preview da API Multi-Tenant
            </p>
            <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
              Application Plane em preparação (Etapa 2)
            </h1>
            <p className="mt-2 max-w-2xl text-sm text-ink-secondary">
              Os endpoints multi-tenant (<code>X-Tenant-ID</code>, <code>/api/v1/workspaces</code>,{" "}
              <code>/api/v1/governance/summary</code>) já estão ativos abaixo. O console completo de
              submissão, timeline ao vivo e visualizador de evidências chega na Etapa 2.
            </p>
          </div>

          {health ? (
            <Badge variant="confirmed" className="w-fit font-mono text-[11px]">
              <CheckCircle2 className="h-3 w-3" />
              API ONLINE · Hard Limit {health.max_repro_attempts}
            </Badge>
          ) : (
            <Badge variant="outline" className="w-fit font-mono text-[11px]">
              {loading ? "Conectando API..." : "API offline"}
            </Badge>
          )}
        </div>

        {error && (
          <Card className="mt-6 border-amber-500/40 bg-amber-500/5">
            <CardContent className="pt-6 text-xs text-amber-800 dark:text-amber-300">
              Não foi possível consultar a API FastAPI via proxy Vite ({error}). Inicie{" "}
              <code>uv run uvicorn api.main:app --host 127.0.0.1 --port 8000</code> para ver os
              workspaces ao vivo.
            </CardContent>
          </Card>
        )}

        <div className="mt-8 grid grid-cols-1 gap-4 md:grid-cols-3">
          {workspaces.map((ws) => {
            const isSelected = ws.tenant_id === selectedTenant;
            return (
              <Card
                key={ws.tenant_id}
                className={cn(
                  isSelected &&
                    "border-[#4F46E5] ring-1 ring-[#4F46E5]/20 dark:border-[#6366F1]",
                )}
              >
                <CardHeader className="pb-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-hairline bg-surface-muted">
                      <Building2 className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                    </span>
                    <div className="flex items-center gap-1.5">
                      <Badge variant={isSelected ? "indigo" : "secondary"}>{ws.plan}</Badge>
                      <Badge variant="outline" className="font-mono text-[10.5px]">
                        {ws.isolation_model}
                      </Badge>
                    </div>
                  </div>
                  <CardTitle className="pt-3">{ws.name}</CardTitle>
                  <CardDescription className="font-mono text-xs">
                    X-Tenant-ID: {ws.tenant_id}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-xs leading-relaxed text-ink-secondary">{ws.description}</p>
                  <div className="grid grid-cols-2 gap-2 border-t border-hairline pt-3 font-mono text-xs">
                    <div>
                      <span className="block text-[10.5px] text-ink-muted">Execuções</span>
                      <span className="font-semibold text-ink tabular-nums">{ws.runs_count}</span>
                    </div>
                    <div>
                      <span className="block text-[10.5px] text-ink-muted">Tokens</span>
                      <span className="font-semibold text-ink tabular-nums">
                        {new Intl.NumberFormat("pt-BR").format(ws.total_tokens)}
                      </span>
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>

        <Card className="mt-8">
          <CardContent className="flex flex-col gap-4 pt-6 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <Layers className="mt-0.5 h-5 w-5 shrink-0 text-[#4F46E5] dark:text-[#818CF8]" />
              <div>
                <p className="text-sm font-medium text-ink">
                  Explore a documentação OpenAPI dos novos endpoints v1
                </p>
                <p className="text-xs text-ink-secondary">
                  O console legado permanece preservado em <code>http://127.0.0.1:8000/</code> até a
                  virada de build na Etapa 3.
                </p>
              </div>
            </div>
            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className={cn(buttonVariants({ variant: "outline", size: "sm" }), "shrink-0")}
            >
              Abrir Swagger /docs
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
