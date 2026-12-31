import { Container, Filter, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

const STEPS = [
  {
    number: "01",
    title: "Triagem & Early Exit",
    stack: "FastMCP",
    icon: Filter,
    description:
      "O Triage Agent sanitiza o relato bruto, classifica severidade e rota alvo e consulta o backlog via search_existing_issues. Duplicatas encerram imediatamente com zero sessões de navegador.",
    guarantees: ["search_existing_issues", "0 browser em DUPLICATE"],
    badgeVariant: "duplicate" as const,
  },
  {
    number: "02",
    title: "Reprodução Determinística",
    stack: "Playwright MCP + Sandbox Docker",
    icon: Container,
    description:
      "O Repro Agent navega via Accessibility Snapshots (sem enviar imagens base64 ao LLM). O Test Writer grava um teste pytest-playwright descartável em e2e/.scratch/ e executa em Chromium isolado.",
    guarantees: ["Accessibility Snapshots", "Timeout 45s · retain-on-failure"],
    badgeVariant: "brand" as const,
  },
  {
    number: "03",
    title: "Auditoria Isolada",
    stack: "QA Judge + Hard Limit",
    icon: ShieldCheck,
    description:
      "O Independent QA Judge audita apenas raw_report, código .py e logs/trace, sem acesso ao chain-of-thought da exploração. Trava determinística em 4 tentativas impede loops de tokens e alucinações.",
    guarantees: ["Zero CoT Leakage", "Hard Limit <= 4 tentativas"],
    badgeVariant: "confirmed" as const,
  },
] as const;

export function HowItWorksSection() {
  return (
    <section id="como-funciona" className="scroll-mt-20 border-b border-hairline bg-surface/50">
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
        <div className="max-w-2xl">
          <p className="font-mono text-xs font-medium uppercase tracking-wider text-[#0D9488] dark:text-[#2DD4BF]">
            Como Funciona
          </p>
          <h2 className="mt-2 text-2xl font-semibold tracking-[-0.025em] text-ink sm:text-3xl">
            Do relato ambíguo à prova executável em três estágios determinísticos
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
            Cada agente opera sob contratos tipados Pydantic v2 e ferramentas MCP verificadas,
            separando exploração, geração de código e auditoria final.
          </p>
        </div>

        {/* Connected-Node Stage Track (Desktop) */}
        <div
          aria-hidden="true"
          className="relative mt-10 hidden grid-cols-3 items-center lg:grid"
        >
          <div className="pointer-events-none absolute left-[16.66%] right-[16.66%] top-1/2 h-[2px] -translate-y-1/2 bg-gradient-to-r from-[#0284C7] via-[#0D9488] to-[#10B981] opacity-55" />
          {STEPS.map((step) => (
            <div key={step.number} className="relative z-10 flex justify-center">
              <span className="inline-flex h-7 items-center gap-1.5 rounded-full border border-[#0D9488]/30 bg-surface px-3 font-mono text-[11px] font-semibold text-[#0D9488] shadow-xs dark:border-[#2DD4BF]/35 dark:text-[#2DD4BF]">
                <span className="h-2 w-2 rounded-full bg-[#0D9488] dark:bg-[#2DD4BF]" />
                STAGE {step.number}
              </span>
            </div>
          ))}
        </div>

        <div className="mt-10 grid grid-cols-1 gap-6 lg:mt-5 lg:grid-cols-3">
          {STEPS.map((step) => {
            const Icon = step.icon;
            return (
              <Card key={step.number} className="flex flex-col justify-between">
                <CardHeader>
                  <div className="flex items-center justify-between">
                    <span className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-hairline bg-surface-muted text-ink">
                      <Icon className="h-4.5 w-4.5 text-[#0D9488] dark:text-[#2DD4BF]" />
                    </span>
                    <span className="font-mono text-xs font-semibold text-ink-muted">
                      STEP {step.number}
                    </span>
                  </div>
                  <div className="pt-3">
                    <Badge variant={step.badgeVariant} className="mb-2.5 font-mono text-[11px]">
                      {step.stack}
                    </Badge>
                    <CardTitle className="text-lg">{step.title}</CardTitle>
                  </div>
                  <CardDescription className="pt-1">{step.description}</CardDescription>
                </CardHeader>

                <CardContent>
                  <div className="flex flex-wrap gap-2 border-t border-hairline pt-4">
                    {step.guarantees.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-md border border-hairline bg-surface-muted/70 px-2 py-1 font-mono text-[11px] text-ink-secondary"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </div>
    </section>
  );
}
