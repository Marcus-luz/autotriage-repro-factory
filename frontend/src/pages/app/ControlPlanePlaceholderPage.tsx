import { ArrowLeft, BarChart3, Plus, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { useTenant } from "@/components/tenant-provider";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";

export function ControlPlanePlaceholderPage({
  section,
}: {
  section: "evals" | "governance";
}) {
  const { activeWorkspace } = useTenant();
  const isEvals = section === "evals";
  const Icon = isEvals ? BarChart3 : ShieldCheck;

  return (
    <div className="mx-auto max-w-4xl px-4 py-12 sm:px-6 lg:px-8">
      <Card>
        <CardContent className="flex flex-col items-center justify-center px-6 py-14 text-center">
          <span className="inline-flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-surface-muted text-[#4F46E5] dark:text-[#818CF8]">
            <Icon className="h-5 w-5" />
          </span>

          <Badge variant="indigo" className="mt-4 font-mono text-[10.5px]">
            Control Plane · Reservado para a Etapa 3
          </Badge>

          <h1 className="mt-3 text-xl font-semibold tracking-tight text-ink sm:text-2xl">
            {isEvals
              ? "Painel de Benchmarks e Matriz de Cenários"
              : "Governança Multi-Tenant, Políticas e Auditoria"}
          </h1>

          <p className="mt-2 max-w-lg text-sm leading-relaxed text-ink-secondary">
            {isEvals
              ? "A visualização interativa completa da suíte de 14 cenários (/api/v1/evals/latest) será habilitada na Etapa 3. Os dados de benchmark já alimentam a Landing Page ao vivo."
              : `O console executivo conectado a /api/v1/governance/summary será habilitado na Etapa 3. Seu workspace ativo (${activeWorkspace.name}) já contabiliza consumo e isolamento em tempo real.`}
          </p>

          <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
            <Link to="/app" className={buttonVariants({ variant: "outline" })}>
              <ArrowLeft className="h-4 w-4" />
              Voltar para Overview
            </Link>
            <Link to="/app/new" className={buttonVariants({ variant: "default" })}>
              <Plus className="h-4 w-4" />
              Nova Investigação
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
