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
        indigo:
          "border-[#4F46E5]/25 bg-[#4F46E5]/8 text-[#4F46E5] dark:border-[#818CF8]/30 dark:bg-[#4F46E5]/15 dark:text-[#A5B4FC]",
        confirmed:
          "border-emerald-600/25 bg-emerald-500/10 text-emerald-700 dark:border-emerald-400/25 dark:bg-emerald-500/15 dark:text-emerald-300",
        duplicate:
          "border-violet-600/25 bg-violet-500/10 text-violet-700 dark:border-violet-400/25 dark:bg-violet-500/15 dark:text-violet-300",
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
