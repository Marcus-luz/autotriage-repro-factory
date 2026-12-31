import { Cpu, FileLock2, Layers, Lock, Network, Shield } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

const SECURITY_PILLARS = [
  {
    icon: Layers,
    title: "Isolamento Multi-Tenant (Pool / Bridge / Silo)",
    tag: "X-Tenant-ID",
    description:
      "Particionamento nativo por tenant_id indexado em Pool Model na API REST v1, impedindo leitura cruzada de relatórios e artefatos (HTTP 404 anti-enumeração) com trilha direta para Bridge e Silo.",
  },
  {
    icon: FileLock2,
    title: "Defesa em Profundidade contra Path Traversal",
    tag: "raw_path + is_relative_to",
    description:
      "Middleware bloqueando .., %2e%2e, barras codificadas, dotfiles e symlinks, aliado à verificação estrita de posse por (tenant_id, report_id) confinada a data/reports/ e e2e/.scratch/.",
  },
  {
    icon: Lock,
    title: "Strict Msgpack no Checkpointer LangGraph",
    tag: "pickle_fallback=False",
    description:
      "AsyncSqliteSaver configurado com JsonPlusSerializer e allowlist fechada apenas para os 5 contratos Pydantic do grafo (LANGGRAPH_STRICT_MSGPACK=true), bloqueando desserialização arbitrária.",
  },
  {
    icon: Cpu,
    title: "Governança de Workloads de IA",
    tag: "Groq ↔ Gemini 429 Fallback",
    description:
      "Fallback resiliente entre Free Tiers em HTTP 429/503, rede Docker interna sandbox-net (internal: true), redação automática de chaves/tokens em erros e controle de consumo por workspace.",
  },
] as const;

export function ArchitectureSection() {
  return (
    <section id="arquitetura" className="scroll-mt-20 border-b border-hairline bg-canvas">
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
        <div className="max-w-2xl">
          <p className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
            Arquitetura SaaS &amp; Segurança Enterprise
          </p>
          <h2 className="mt-2 text-2xl font-semibold tracking-[-0.025em] text-ink sm:text-3xl">
            Application Plane operacional separado do Control Plane de governança
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
            Projetado com a disciplina de plataformas B2B modernas: isolamento por tenant na camada de
            execução e visibilidade centralizada de custo, políticas e auditoria no plano de controle.
          </p>
        </div>

        {/* Dual-Plane Visual Architectural Split */}
        <div className="mt-10 grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="border-hairline">
            <CardHeader className="pb-4">
              <div className="flex items-center justify-between gap-2">
                <Badge variant="indigo" className="font-mono text-[11px]">
                  Application Plane · /app
                </Badge>
                <Network className="h-4 w-4 text-ink-muted" />
              </div>
              <CardTitle className="pt-2 text-lg">Operação Multi-Tenant por Workspace</CardTitle>
              <CardDescription>
                Experiência dedicada para times de engenharia e QA submeterem relatos, acompanharem
                execuções assíncronas e inspecionarem evidências isoladas por tenant.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {[
                "POST /api/v1/reports (202 Accepted)",
                "Escopo obrigatório X-Tenant-ID",
                "Execução serializada Semaphore(1)",
                "Artifacts: .py, .png, trace.zip, .webm",
              ].map((item) => (
                <div
                  key={item}
                  className="rounded-lg border border-hairline bg-surface-muted/60 px-3 py-2 font-mono text-[11.5px] text-ink-secondary"
                >
                  {item}
                </div>
              ))}
            </CardContent>
          </Card>

          <Card className="border-hairline">
            <CardHeader className="pb-4">
              <div className="flex items-center justify-between gap-2">
                <Badge variant="secondary" className="font-mono text-[11px]">
                  Control Plane · /admin
                </Badge>
                <Shield className="h-4 w-4 text-ink-muted" />
              </div>
              <CardTitle className="pt-2 text-lg">Governança, Consumo &amp; Auditoria</CardTitle>
              <CardDescription>
                Painel centralizado alimentado por /api/v1/governance/summary para monitorar tokens
                por tenant, eficiência de Early Exit e conformidade de políticas globais.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {[
                "GET /api/v1/workspaces (aggregates)",
                "GET /api/v1/governance/summary",
                "Políticas: Hard Limit & Strict Msgpack",
                "Trilha de auditoria por execução",
              ].map((item) => (
                <div
                  key={item}
                  className="rounded-lg border border-hairline bg-surface-muted/60 px-3 py-2 font-mono text-[11.5px] text-ink-secondary"
                >
                  {item}
                </div>
              ))}
            </CardContent>
          </Card>
        </div>

        {/* 4 Security Pillars */}
        <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
          {SECURITY_PILLARS.map((pillar) => {
            const Icon = pillar.icon;
            return (
              <Card key={pillar.title}>
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-hairline bg-surface-muted">
                      <Icon className="h-4 w-4 text-[#4F46E5] dark:text-[#818CF8]" />
                    </span>
                    <span className="rounded-md border border-hairline bg-surface-muted/70 px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                      {pillar.tag}
                    </span>
                  </div>
                  <CardTitle className="pt-3">{pillar.title}</CardTitle>
                  <CardDescription className="pt-1">{pillar.description}</CardDescription>
                </CardHeader>
              </Card>
            );
          })}
        </div>
      </div>
    </section>
  );
}
