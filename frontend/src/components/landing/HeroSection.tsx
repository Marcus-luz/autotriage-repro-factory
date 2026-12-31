import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  FileArchive,
  FileCode2,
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

function HeroCircuitBackdrop() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 overflow-hidden select-none"
    >
      <svg
        viewBox="0 0 1440 680"
        fill="none"
        preserveAspectRatio="xMidYMid slice"
        xmlns="http://www.w3.org/2000/svg"
        className="h-full w-full opacity-[0.22] dark:opacity-[0.26]"
      >
        <defs>
          <linearGradient id="hero-circuit-teal" x1="0" y1="0" x2="1440" y2="680" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#0D9488" />
            <stop offset="55%" stopColor="#0891B2" />
            <stop offset="100%" stopColor="#0284C7" />
          </linearGradient>
          <radialGradient id="hero-circuit-fade" cx="76%" cy="62%" r="64%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="1" />
            <stop offset="58%" stopColor="#FFFFFF" stopOpacity="0.58" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0.08" />
          </radialGradient>
          <mask id="hero-circuit-mask">
            <rect width="1440" height="680" fill="url(#hero-circuit-fade)" />
          </mask>
        </defs>

        <g mask="url(#hero-circuit-mask)" stroke="url(#hero-circuit-teal)" strokeLinecap="round" strokeLinejoin="round">
          {/* Subtle upper-left intake trace */}
          <path d="M -20 96 H 128 Q 144 96 144 112 V 168 Q 144 184 160 184 H 264" strokeWidth="1.25" opacity="0.55" />
          <path d="M 48 560 H 196 Q 212 560 212 544 V 488 Q 212 472 228 472 H 340" strokeWidth="1.25" opacity="0.45" />
          <circle cx="264" cy="184" r="3.5" fill="#0D9488" stroke="none" opacity="0.65" />
          <circle cx="340" cy="472" r="3.5" fill="#0284C7" stroke="none" opacity="0.55" />

          {/* Main orthogonal signal rails (inspired by brand board bottom-right collateral) */}
          <path d="M 710 56 H 896 Q 912 56 912 72 V 146 Q 912 162 928 162 H 1110" strokeWidth="1.4" />
          <path d="M 1184 162 H 1272 Q 1288 162 1288 178 V 286" strokeWidth="1.4" />
          <path d="M 1038 258 H 1136 Q 1152 258 1152 274 V 332 Q 1152 348 1168 348 H 1244" strokeWidth="1.4" />
          <path d="M 860 566 H 1044 Q 1060 566 1060 550 V 454 Q 1060 438 1076 438 H 1226" strokeWidth="1.4" />
          <path d="M 1288 398 V 498 Q 1288 514 1304 514 H 1460" strokeWidth="1.4" />
          <path d="M 1130 582 H 1248 Q 1264 582 1264 598 V 660" strokeWidth="1.25" strokeDasharray="5 6" opacity="0.7" />
          <path d="M 1344 128 H 1456" strokeWidth="1.25" strokeDasharray="4 6" opacity="0.7" />
          <path d="M 1344 128 V 232 Q 1344 248 1360 248 H 1456" strokeWidth="1.25" opacity="0.7" />

          {/* Circuit junction nodes */}
          <circle cx="912" cy="112" r="4" fill="#F8FAFC" strokeWidth="1.5" />
          <circle cx="1060" cy="496" r="4" fill="#F8FAFC" strokeWidth="1.5" />
          <circle cx="1152" cy="306" r="3.5" fill="#0D9488" stroke="none" />
          <circle cx="1288" cy="236" r="3.5" fill="#0284C7" stroke="none" />
          <circle cx="1344" cy="128" r="4" fill="#F8FAFC" strokeWidth="1.5" />
          <circle cx="860" cy="566" r="3.5" fill="#0D9488" stroke="none" />

          {/* Node 1: Geometric Bug Report Glyph (Upper-Right Intake) */}
          <g transform="translate(1148, 162)">
            <circle cx="0" cy="0" r="24" fill="#0D9488" fillOpacity="0.06" strokeWidth="1.35" />
            <ellipse cx="0" cy="2" rx="7.5" ry="9.5" strokeWidth="1.5" />
            <path d="M -4 -7.5 C -4 -11 4 -11 4 -7.5" strokeWidth="1.4" />
            <path d="M -3 -10.5 L -6.5 -14 M 3 -10.5 L 6.5 -14" strokeWidth="1.3" />
            <path d="M -7.5 -2 H -13 M -8 3 H -13.5 M -7 8 H -12" strokeWidth="1.3" />
            <path d="M 7.5 -2 H 13 M 8 3 H 13.5 M 7 8 H 12" strokeWidth="1.3" />
            <path d="M 0 -5 V 11.5" strokeWidth="1.2" opacity="0.7" />
          </g>

          {/* Node 2: Isometric Sandbox Container Cube (Mid-Right Execution) */}
          <g transform="translate(1288, 344)">
            <polygon points="0,-32 28,-16 28,16 0,32 -28,16 -28,-16" fill="#0284C7" fillOpacity="0.07" strokeWidth="1.5" />
            <path d="M 0,-32 V 0 M 0,0 L 28,-16 M 0,0 L -28,-16 M 0,0 V 32" strokeWidth="1.35" />
            <path d="M -18,-10 L -18,10 M -9,-5 L -9,15" strokeWidth="1.1" opacity="0.55" />
            <path d="M 10,-6 L 20,-12 M 10,4 L 20,-2 M 10,14 L 20,8" strokeWidth="1.1" opacity="0.55" />
          </g>

          {/* Node 3: Verified Test Shield Cube (Lower-Right Confirmed Artifact) */}
          <g transform="translate(1152, 514)">
            <polygon points="0,-24 21,-12 21,12 0,24 -21,12 -21,-12" fill="#0D9488" fillOpacity="0.09" strokeWidth="1.5" />
            <path d="M -7.5 1 L -2 6.5 L 8.5 -5.5" stroke="#0D9488" strokeWidth="2.1" />
          </g>
        </g>
      </svg>
    </div>
  );
}

export function HeroSection() {
  return (
    <section className="relative overflow-x-clip border-b border-hairline bg-hero-brand-tint">
      <HeroCircuitBackdrop />

      <div className="relative z-10 mx-auto max-w-6xl px-4 pt-8 pb-12 sm:px-6 sm:pt-10 sm:pb-14 lg:px-8 lg:pt-12 lg:pb-16">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12 lg:gap-10">
          {/* Editorial Copy */}
          <div className="min-w-0 lg:col-span-6">
            <Badge
              variant="outline"
              className="mb-4 max-w-full whitespace-normal bg-surface/90 px-3 py-1 text-xs leading-snug backdrop-blur-xs"
            >
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full bg-gradient-to-r from-[#0D9488] to-[#0284C7]"
                aria-hidden="true"
              />
              LangGraph · FastMCP · Playwright MCP · 100% Free Tier
            </Badge>

            <h1 className="text-3xl font-semibold tracking-[-0.03em] leading-[1.09] text-ink sm:text-5xl">
              Transforme relatos vagos de bugs em testes Playwright comprovados,{" "}
              <span className="bg-gradient-to-r from-[#0D9488] to-[#0284C7] bg-clip-text text-transparent dark:from-[#2DD4BF] dark:to-[#38BDF8]">
                sem alucinações
              </span>
            </h1>

            <p className="mt-4 max-w-xl text-base leading-relaxed text-ink-secondary sm:text-lg">
              Elimine horas de triagem manual e tickets &ldquo;não reproduzíveis&rdquo;. Nosso
              pipeline autônomo executa{" "}
              <strong className="font-medium text-ink">Triagem Early Exit</strong> em duplicatas,{" "}
              <strong className="font-medium text-ink">Reprodução em Sandbox</strong> via{" "}
              <em>Accessibility Snapshots</em> e{" "}
              <strong className="font-medium text-ink">Auditoria Independente</strong> antes de
              confirmar qualquer falha.
            </p>

            <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center">
              <Link
                to="/app/new?preset=bug2"
                className={cn(buttonVariants({ variant: "brand", size: "lg" }), "w-full sm:w-auto")}
              >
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

            <div className="mt-6 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-ink-secondary">
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#0D9488] dark:text-[#2DD4BF]" />
                Zero Vision LLM (A11y Snapshots)
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#0D9488] dark:text-[#2DD4BF]" />
                Hard Limit determinístico &le; 4
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-[#0D9488] dark:text-[#2DD4BF]" />
                Sandbox descartável <code className="text-ink">e2e/.scratch/</code>
              </span>
            </div>
          </div>

          {/* Interactive Investigation Mockup Card */}
          <div className="min-w-0 lg:col-span-6">
            <Card className="overflow-hidden border-hairline bg-surface/95 shadow-[0_14px_38px_-14px_rgba(9,9,11,0.14)] backdrop-blur-xs dark:shadow-none">
              {/* Top Meta Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-muted/70 px-4 py-2.5">
                <div className="flex min-w-0 items-center gap-2">
                  <Terminal className="h-3.5 w-3.5 shrink-0 text-[#0D9488] dark:text-[#2DD4BF]" />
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
              <div className="border-b border-hairline px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-medium text-ink">
                    Bug 2: Busca com <code className="rounded bg-surface-muted px-1 py-0.5">%</code>{" "}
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

                {/* Connected-Node Technical Pipeline Strip */}
                <ol
                  aria-label="Fluxo do pipeline verificado"
                  className="mt-3 grid grid-cols-5 items-start pt-1"
                >
                  {PIPELINE_STEPS.map((step, idx) => {
                    const isFinal = idx === PIPELINE_STEPS.length - 1;
                    return (
                      <li
                        key={step}
                        className="relative flex flex-col items-center text-center"
                      >
                        {idx > 0 && (
                          <span
                            aria-hidden="true"
                            className="pointer-events-none absolute right-1/2 top-2.5 h-[2px] w-1/2 -translate-y-1/2 bg-[#0D9488]"
                          />
                        )}
                        {!isFinal && (
                          <span
                            aria-hidden="true"
                            className="pointer-events-none absolute left-1/2 top-2.5 h-[2px] w-1/2 -translate-y-1/2 bg-[#0D9488]"
                          />
                        )}
                        <span
                          className={cn(
                            "relative z-10 inline-flex h-5 w-5 items-center justify-center rounded-full text-white shadow-xs",
                            isFinal
                              ? "bg-[#10B981] ring-3 ring-[#10B981]/20"
                              : "bg-[#0D9488]",
                          )}
                        >
                          <Check className="h-3 w-3 stroke-[2.6]" />
                        </span>
                        <span className="mt-1.5 text-[10px] font-medium leading-none text-ink-secondary">
                          {step}
                        </span>
                      </li>
                    );
                  })}
                </ol>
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
                      <div className="flex items-center justify-between border-b border-hairline px-3 py-2 font-mono text-[11px] text-ink-secondary">
                        <span className="truncate">e2e/.scratch/test_repro_bug2_percent_500.py</span>
                        <span className="shrink-0 text-red-600 dark:text-red-400">FAILED (0.42s)</span>
                      </div>
                      <pre className="overflow-x-auto p-3 font-mono text-[11.5px] leading-relaxed text-ink">
                        <code>
                          {SPEC_CODE_LINES.map((line) => (
                            <div
                              key={line.num}
                              className={cn(
                                "flex gap-3 rounded-xs px-1.5",
                                line.highlight &&
                                  "bg-red-500/10 font-medium text-red-700 dark:bg-red-500/15 dark:text-red-300",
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

                      <div className="space-y-3 bg-canvas/70 p-4">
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

                      <div className="flex flex-wrap items-center gap-2 border-t border-hairline bg-surface-muted/50 px-3 py-2 font-mono text-[11px] text-ink-secondary">
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <ImageIcon className="h-3 w-3 text-[#0D9488]" />
                          failure_bug2.png
                        </span>
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <FileArchive className="h-3 w-3 text-[#0D9488]" />
                          trace.zip
                        </span>
                        <span className="inline-flex items-center gap-1 rounded border border-hairline bg-surface px-2 py-0.5">
                          <Film className="h-3 w-3 text-[#0D9488]" />
                          video.webm
                        </span>
                      </div>
                    </div>
                  </TabsContent>

                  {/* Tab 3: Isolated Independent QA Judge Verdict */}
                  <TabsContent value="verdict">
                    <div className="space-y-3 rounded-lg border border-hairline bg-surface-muted/40 p-3.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                          <span className="text-xs font-semibold text-ink">
                            Independent QA Judge
                          </span>
                        </div>
                        <Badge variant="brand" className="font-mono text-[10.5px]">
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

                      <div className="grid grid-cols-3 gap-2 font-mono text-[11px]">
                        <div className="rounded-md border border-hairline bg-surface px-2.5 py-2">
                          <span className="block text-[10px] text-ink-muted">Decisão</span>
                          <span className="font-semibold text-emerald-600 dark:text-emerald-400">
                            CONFIRMED
                          </span>
                        </div>
                        <div className="rounded-md border border-hairline bg-surface px-2.5 py-2">
                          <span className="block text-[10px] text-ink-muted">Exit Code</span>
                          <span className="font-semibold text-ink">1 (falha real)</span>
                        </div>
                        <div className="rounded-md border border-hairline bg-surface px-2.5 py-2">
                          <span className="block text-[10px] text-ink-muted">Guardrail</span>
                          <span className="font-semibold text-[#0D9488] dark:text-[#2DD4BF]">
                            CoT Isolado
                          </span>
                        </div>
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
