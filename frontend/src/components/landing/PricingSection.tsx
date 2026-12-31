import { ArrowRight, Check } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";

const TIERS = [
  {
    name: "Starter",
    isolation: "Pool",
    tagline: "Free Tier LLM · Sandbox Rápido",
    priceLabel: "R$ 0",
    priceSub: "open-source / free tier",
    demoTenant: "demo-qa",
    demoName: "Demo QA Lab",
    highlighted: false,
    features: [
      "Isolamento Pool (tabelas compartilhadas com tenant_id)",
      "Groq + Gemini Flash Free Tier com fallback HTTP 429",
      "Triagem Early Exit em duplicatas via FastMCP",
      "Sandbox descartável e2e/.scratch/ com timeout 45s",
      "Evidências .py, screenshot, trace.zip e vídeo .webm",
    ],
    ctaLabel: "Testar Demo QA Lab",
  },
  {
    name: "Pro",
    isolation: "Bridge",
    tagline: "Schema-per-Tenant + Usage Metering",
    priceLabel: "Pro Tier",
    priceSub: "arquitetura B2B multi-workspace",
    demoTenant: "default",
    demoName: "Acme E-commerce",
    highlighted: true,
    features: [
      "Isolamento Bridge (schema-per-tenant dedicado)",
      "Usage Metering de tokens input/output por workspace",
      "Control Plane com taxa de Early Exit e distribuição de vereditos",
      "Políticas configuráveis de Hard Limit (MAX_REPRO_ATTEMPTS)",
      "Exportação estruturada JSON/Markdown e webhooks de triagem",
    ],
    ctaLabel: "Abrir Acme E-commerce",
  },
  {
    name: "Enterprise",
    isolation: "Silo",
    tagline: "SSO SAML/OIDC, SCIM & Audit Logs SIEM",
    priceLabel: "Enterprise",
    priceSub: "compliance & isolamento dedicado",
    demoTenant: "fintech-sandbox",
    demoName: "PampaPay Fintech",
    highlighted: false,
    features: [
      "Isolamento Silo (instância e banco dedicados por organização)",
      "SSO corporativo (SAML 2.0 / OIDC) e provisionamento SCIM",
      "Streaming de Audit Logs imutáveis para SIEM externo",
      "Rede sandbox dedicada (internal: true) + Strict Msgpack",
      "SLA de governança zero-alucinação com QA Judge isolado",
    ],
    ctaLabel: "Explorar PampaPay Fintech",
  },
] as const;

export function PricingSection() {
  return (
    <section id="planos" className="scroll-mt-20 border-b border-hairline bg-surface/50">
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="max-w-2xl">
            <p className="font-mono text-xs font-medium uppercase tracking-wider text-[#4F46E5] dark:text-[#818CF8]">
              Planos &amp; Escala (SaaS Tiers)
            </p>
            <h2 className="mt-2 text-2xl font-semibold tracking-[-0.025em] text-ink sm:text-3xl">
              Arquitetura preparada para escalar de Free Tier a Silo Enterprise
            </h2>
            <p className="mt-3 text-sm leading-relaxed text-ink-secondary sm:text-base">
              Modelagem demonstrável de produto SaaS: toda a stack local roda{" "}
              <strong className="font-medium text-ink">100% em Free Tier e Open Source</strong>,
              já estruturada com os workspaces seed e níveis de isolamento abaixo.
            </p>
          </div>
          <Badge
            variant="outline"
            className="w-fit max-w-full whitespace-normal bg-surface font-mono text-[11px]"
          >
            Arquitetura Demonstrável · 3 Workspaces Seed Ativos
          </Badge>
        </div>

        <div className="mt-10 grid grid-cols-1 gap-6 lg:grid-cols-3">
          {TIERS.map((tier) => (
            <Card
              key={tier.name}
              className={cn(
                "flex flex-col justify-between",
                tier.highlighted &&
                  "border-[#4F46E5] ring-1 ring-[#4F46E5]/20 dark:border-[#6366F1]",
              )}
            >
              <div>
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="text-lg">{tier.name}</CardTitle>
                    <div className="flex items-center gap-1.5">
                      {tier.highlighted && <Badge variant="indigo">Recomendado</Badge>}
                      <Badge variant="secondary" className="font-mono text-[11px]">
                        {tier.isolation}
                      </Badge>
                    </div>
                  </div>
                  <CardDescription>{tier.tagline}</CardDescription>

                  <div className="pt-4">
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                      <span className="whitespace-nowrap text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
                        {tier.priceLabel}
                      </span>
                      <span className="text-xs text-ink-muted">{tier.priceSub}</span>
                    </div>
                    <p className="mt-2 font-mono text-[11px] text-ink-secondary">
                      Workspace seed: <span className="text-ink">{tier.demoName}</span> (
                      <code>{tier.demoTenant}</code>)
                    </p>
                  </div>
                </CardHeader>

                <CardContent>
                  <Separator className="mb-5" />
                  <ul className="space-y-2.5 text-sm text-ink-secondary">
                    {tier.features.map((feature) => (
                      <li key={feature} className="flex items-start gap-2.5">
                        <Check className="mt-0.5 h-4 w-4 shrink-0 text-[#4F46E5] dark:text-[#818CF8]" />
                        <span className="leading-snug">{feature}</span>
                      </li>
                    ))}
                  </ul>
                </CardContent>
              </div>

              <CardFooter className="pt-2">
                <Link
                  to={`/app?tenant=${tier.demoTenant}`}
                  className={cn(
                    buttonVariants({
                      variant: tier.highlighted ? "default" : "outline",
                      size: "default",
                    }),
                    "w-full",
                  )}
                >
                  {tier.ctaLabel}
                  <ArrowRight className="h-4 w-4" />
                </Link>
              </CardFooter>
            </Card>
          ))}
        </div>
      </div>
    </section>
  );
}
