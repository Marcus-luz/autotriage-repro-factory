import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  FileCode2,
  FileArchive,
  Film,
  Image as ImageIcon,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

const PIPELINE_STEPS = ["Triagem", "Repro", "Test Writer", "QA Judge", "Publish"] as const;

const SPEC_CODE_LINES = [
  { num: 1, text: "import os" },
  { num: 2, text: "from playwright.sync_api import Page, expect" },
  { num: 3, text: "" },
  { num: 4, text: "def test_bug2_search_percent_500(page: Page) -> None:" },
  { num: 5, text: '    base_url = os.environ["TARGET_APP_URL"].rstrip("/")' },
  { num: 6, text: '    page.goto(f"{base_url}/products")' },
  { num: 7, text: '    page.get_by_label("Buscar produtos").fill("%")' },
  { num: 8, text: '    with page.expect_response("**/api/products*") as res:' },
  { num: 9, text: '        page.get_by_role("button", name="Buscar").click()' },
  { num: 10, text: "    assert res.value.status == 200  # FALHOU: HTTP 500", highlight: true },
  { num: 11, text: '    expect(page.locator("[role=\'alert\']")).to_have_count(0)' },
];

export function HeroSection() {
  return (
    <section className="relative overflow-x-clip border-b border-hairline bg-editorial-grid">
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 sm:py-24 lg:px-8 lg:py-28">
        <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-12 lg:gap-10">
          {/* Editorial Copy */}
          <div className="min-w-0 lg:col-span-6">
            <Badge
              variant="outline"
              className="mb-6 max-w-full whitespace-normal bg-surface px-3 py-1 text-xs leading-snug"
            >
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#4F46E5]" aria-hidden="true" />
              LangGraph · FastMCP · Playwright MCP · 100% Free Tier
            </Badge>

            <h1 className="text-3xl font-semibold tracking-[-0.03em] leading-[1.1] text-ink sm:text-5xl">
              Transforme relatos vagos de bugs em testes Playwright comprovados —{" "}
              <span className="text-[#4F46E5] dark:text-[#818CF8]">sem alucinações</span>
            </h1>

            <p className="mt-5 max-w-xl text-base leading-relaxed text-ink-secondary sm:text-lg">
              Elimine horas de triagem manual e tickets &ldquo;não reproduzíveis&rdquo;. Nosso
              pipeline autônomo executa{" "}
              <strong className="font-medium text-ink">Triagem Early Exit</strong> em duplicatas,{" "}
              <strong className="font-medium text-ink">Reprodução em Sandbox</strong> via{" "}
              <em>Accessibility Snapshots</em> e{" "}
              <strong className="font-medium text-ink">Auditoria Independente</strong> antes de
              confirmar qualquer falha.
            </p>

            <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
              <Link to="/app" className={cn(buttonVariants({ size: "lg" }), "w-full sm:w-auto")}>
                Explorar Demo Interativa
                <ArrowRight className="h-4 w-4" />
              </Link>
              <a
                href="#benchmark"
                className={cn(
                  buttonVariants({ variant: "outline", size: "lg" }),
                  "w-full sm:w-auto",
                )}
              >
                Ver Benchmark Real
              </a>
            </div>

            <div className="mt-8 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-ink-secondary">
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#4F46E5] dark:text-[#818CF8]" />
                Zero Vision LLM (A11y Snapshots)
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#4F46E5] dark:text-[#818CF8]" />
                Hard Limit determinístico &le; 4
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#4F46E5] dark:text-[#818CF8]" />
                Sandbox descartável <code className="text-ink">e2e/.scratch/</code>
              </span>
            </div>
          </div>

          {/* Interactive Investigation Mockup Card */}
          <div className="min-w-0 lg:col-span-6">
            <Card className="overflow-hidden border-hairline shadow-[0_12px_36px_-12px_rgba(9,9,11,0.12)] dark:shadow-none">
              {/* Top Meta Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-muted/70 px-4 py-3">
                <div className="flex items-center gap-2 min-w-0">
                  <Terminal className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                  <span className="truncate font-mono text-xs font-medium text-ink">
                    REP-20261231-a4f9c2
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant="confirmed">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
                    CONFIRMED
                  </Badge>
                  <span className="rounded-md border border-hairline bg-surface px-2 py-0.5 font-mono text-[11px] font-medium text-ink-secondary tabular-nums">
                    1/4 tentativas
                  </span>
                </div>
              </div>

              {/* Ticket Context Strip */}
              <div className="border-b border-hairline px-4 py-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-medium text-ink">
                    Bug 2 — Busca com <code className="rounded bg-surface-muted px-1 py-0.5">%</code>{" "}
                    dispara HTTP 500
                  </p>
                  <span className="font-mono text-[11px] text-ink-muted">
                    rota <span className="text-ink">/products</span> · exit_code=1
                  </span>
                </div>
                <p className="mt-1 text-xs leading-relaxed text-ink-secondary">
                  &ldquo;Ao pesquisar o caractere &lsquo;%&rsquo; no catálogo de produtos, a vitrine
                  quebra e exibe erro interno da API.&rdquo;
                </p>
              </div>

              {/* Interactive Evidence Tabs */}
              <div className="p-4">
                <Tabs defaultValue="spec">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <TabsList aria-label="Evidências da investigação">
                      <TabsTrigger value="spec">
                        <FileCode2 className="h-3.5 w-3.5" />
                        Teste .py
                      </TabsTrigger>
                      <TabsTrigger value="screenshot">
                        <ImageIcon className="h-3.5 w-3.5" />
                        Evidência
                      </TabsTrigger>
                      <TabsTrigger value="verdict">
                        <ShieldCheck className="h-3.5 w-3.5" />
                        Veredito QA
                      </TabsTrigger>
                    </TabsList>
                    <span className="font-mono text-[11px] text-ink-muted tabular-nums">
                      2.175 tokens · Groq
                    </span>
                  </div>

                  {/* Tab 1: Generated Pytest-Playwright Spec */}
                  <TabsContent value="spec">
                    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-muted/60">
                      <div className="flex items-center justify-between border-b border-hairline px-3 py-2 text-[11px] font-mono text-ink-secondary">
                        <span className="truncate">e2e/.scratch/test_repro_bug2_percent_500.py</span>
                        <span className="shrink-0 text-red-600 dark:text-red-400">FAILED (0.42s)</span>
                      </div>
                      <pre className="overflow-x-auto p-3 text-[11.5px] leading-relaxed font-mono text-ink">
                        <code>
                          {SPEC_CODE_LINES.map((line) => (
                            <div
                              key={line.num}
                              className={cn(
                                "flex gap-3 px-1.5 rounded-xs",
                                line.highlight &&
                                  "bg-red-500/10 text-red-700 dark:bg-red-500/15 dark:text-red-300 font-medium",
                              )}
                            >
                              <span className="w-4 shrink-0 select-none text-right text-ink-muted tabular-nums">
                                {line.num}
                              </span>
                              <span className="whitespace-pre">{line.text || " "}</span>
                            </div>
                          ))}
                        </code>
                      </pre>
                    </div>
                  </TabsContent>

                  {/* Tab 2: Visual Failure Capture Preview */}
                  <TabsContent value="screenshot">
                    <div className="overflow-hidden rounded-lg border border-hairline bg-surface">
                      <div className="flex items-center justify-between border-b border-hairline bg-surface-muted/70 px-3 py-1.5">
                        <div className="flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-zinc-300 dark:bg-zinc-700" />
                          <span className="h-2 w-2 rounded-full bg-zinc-300 dark:bg-zinc-700" />
                          <span className="h-2 w-2 rounded-full bg-zinc-300 dark:bg-zinc-700" />
                        </div>
                        <span className="font-mono text-[10.5px] text-ink-secondary">
                          http://target-app:3000/products?q=%25
                        </span>
                        <span className="font-mono text-[10.5px] text-red-600 dark:text-red-400">
                          HTTP 500
                        </span>
                      </div>

                      <div className="p-4 space-y-3 bg-canvas/70">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold text-ink">AutoTriage Store</span>
                          <span className="font-mono text-[11px] text-ink-muted">Catálogo</span>
                        </div>
                        <div className="flex items-center gap-2">
                          <div className="flex-1 rounded-md border border-hairline bg-surface px-2.5 py-1.5 font-mono text-xs text-ink">
                            %
                          </div>
                          <div className="rounded-md bg-ink px-3 py-1.5 text-xs font-medium text-canvas">
                            Buscar
                          </div>
                        </div>
                        <div
                          role="status"
                          className="flex items-start gap-2 rounded-md border border-red-500/30 bg-red-500/10 p-2.5 text-xs text-red-700 dark:text-red-300"
                        >
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <span>
                            <strong>Erro interno do servidor (HTTP 500):</strong> falha ao processar
                            filtro de busca com caracteres especiais em <code>/api/products</code>.
                          </span>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 border-t border-hairline bg-surface-muted/50 px-3 py-2 text-[11px] font-mono text-ink-secondary">
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <ImageIcon className="h-3 w-3" />
                          failure_bug2.png
                        </span>
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <FileArchive className="h-3 w-3" />
                          trace.zip
                        </span>
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <Film className="h-3 w-3" />
                          video.webm
                        </span>
                      </div>
                    </div>
                  </TabsContent>

                  {/* Tab 3: Isolated Independent QA Judge Verdict */}
                  <TabsContent value="verdict">
                    <div className="rounded-lg border border-hairline bg-surface-muted/40 p-3.5 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                          <span className="text-xs font-semibold text-ink">
                            Independent QA Judge
                          </span>
                        </div>
                        <Badge variant="indigo" className="font-mono text-[10.5px]">
                          Zero CoT Leakage
                        </Badge>
                      </div>

                      <p className="text-xs leading-relaxed text-ink-secondary">
                        Auditoria executada em contexto estritamente isolado (somente{" "}
                        <code className="text-ink">raw_report</code>, código{" "}
                        <code className="text-ink">.py</code> e saída do sandbox). A asserção{" "}
                        <code className="text-ink">status == 200</code> falhou determinísticamente
                        com <code className="text-ink">HTTP 500</code> e artefatos retidos em falha.
                      </p>

                      <Separator />

                      <div className="grid grid-cols-5 gap-1.5">
                        {PIPELINE_STEPS.map((step) => (
                          <div
                            key={step}
                            className="flex flex-col items-center gap-1 rounded-md border border-hairline bg-surface px-1.5 py-2 text-center"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                            <span className="text-[10.5px] font-medium text-ink">{step}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </TabsContent>
                </Tabs>
              </div>
            </Card>
          </div>
        </div>
      </div>
    </section>
  );
}
