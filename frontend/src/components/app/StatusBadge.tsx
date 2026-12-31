import { Badge } from "@/components/ui/badge";
import type { ReportStatus, SeverityLevel } from "@/lib/api";
import { cn } from "@/lib/utils";

const STATUS_CONFIG: Record<
  ReportStatus,
  {
    variant: "confirmed" | "duplicate" | "triage" | "failed" | "indigo" | "secondary";
    dotClass: string;
    pulse: boolean;
    label: string;
  }
> = {
  CONFIRMED: {
    variant: "confirmed",
    dotClass: "bg-emerald-500",
    pulse: false,
    label: "CONFIRMED",
  },
  DUPLICATE: {
    variant: "duplicate",
    dotClass: "bg-violet-500",
    pulse: false,
    label: "DUPLICATE",
  },
  NEEDS_HUMAN_TRIAGE: {
    variant: "triage",
    dotClass: "bg-amber-500",
    pulse: false,
    label: "NEEDS_HUMAN_TRIAGE",
  },
  FAILED: {
    variant: "failed",
    dotClass: "bg-red-500",
    pulse: false,
    label: "FAILED",
  },
  QUEUED: {
    variant: "secondary",
    dotClass: "bg-zinc-400",
    pulse: true,
    label: "QUEUED",
  },
  TRIAGING: {
    variant: "indigo",
    dotClass: "bg-[#4F46E5] dark:bg-[#818CF8]",
    pulse: true,
    label: "TRIAGING",
  },
  REPRODUCING: {
    variant: "indigo",
    dotClass: "bg-[#4F46E5] dark:bg-[#818CF8]",
    pulse: true,
    label: "REPRODUCING",
  },
  WRITING_TEST: {
    variant: "indigo",
    dotClass: "bg-[#4F46E5] dark:bg-[#818CF8]",
    pulse: true,
    label: "WRITING_TEST",
  },
  JUDGING: {
    variant: "indigo",
    dotClass: "bg-[#4F46E5] dark:bg-[#818CF8]",
    pulse: true,
    label: "JUDGING",
  },
};

export function StatusBadge({
  status,
  className,
}: {
  status: ReportStatus;
  className?: string;
}) {
  const cfg = STATUS_CONFIG[status] ?? STATUS_CONFIG.QUEUED;
  return (
    <Badge variant={cfg.variant} className={cn("font-mono text-[11px]", className)}>
      <span
        className={cn("h-1.5 w-1.5 shrink-0 rounded-full", cfg.dotClass, cfg.pulse && "animate-pulse")}
        aria-hidden="true"
      />
      {cfg.label}
    </Badge>
  );
}

const SEVERITY_STYLES: Record<SeverityLevel, { label: string; className: string }> = {
  critical: {
    label: "Crítica",
    className:
      "border-red-600/25 bg-red-500/10 text-red-700 dark:border-red-400/25 dark:bg-red-500/15 dark:text-red-300",
  },
  high: {
    label: "Alta",
    className:
      "border-amber-600/25 bg-amber-500/10 text-amber-800 dark:border-amber-400/25 dark:bg-amber-500/15 dark:text-amber-300",
  },
  medium: {
    label: "Média",
    className: "border-hairline bg-surface-muted text-ink-secondary",
  },
  low: {
    label: "Baixa",
    className: "border-hairline bg-transparent text-ink-muted",
  },
};

export function SeverityBadge({
  severity,
  className,
}: {
  severity: SeverityLevel | null | undefined;
  className?: string;
}) {
  if (!severity) return null;
  const cfg = SEVERITY_STYLES[severity];
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium",
        cfg.className,
        className,
      )}
    >
      {cfg.label}
    </span>
  );
}
