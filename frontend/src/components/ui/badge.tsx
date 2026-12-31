import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "border-transparent bg-ink text-canvas",
        secondary: "border-hairline bg-surface-muted text-ink-secondary",
        outline: "border-hairline bg-transparent text-ink-secondary",
        brand:
          "border-[#0D9488]/25 bg-[#0D9488]/10 text-[#0F766E] dark:border-[#2DD4BF]/30 dark:bg-[#0D9488]/20 dark:text-[#5EEAD4]",
        confirmed:
          "border-emerald-600/25 bg-emerald-500/10 text-emerald-700 dark:border-emerald-400/25 dark:bg-emerald-500/15 dark:text-emerald-300",
        duplicate:
          "border-[#0284C7]/25 bg-[#0284C7]/10 text-[#0369A1] dark:border-[#38BDF8]/30 dark:bg-[#0284C7]/20 dark:text-[#7DD3FC]",
        triage:
          "border-amber-600/25 bg-amber-500/10 text-amber-800 dark:border-amber-400/25 dark:bg-amber-500/15 dark:text-amber-300",
        failed:
          "border-red-600/25 bg-red-500/10 text-red-700 dark:border-red-400/25 dark:bg-red-500/15 dark:text-red-300",
      },
    },
    defaultVariants: {
      variant: "secondary",
    },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
