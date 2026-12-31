import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/50 focus-visible:ring-offset-2 focus-visible:ring-offset-canvas disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
  {
    variants: {
      variant: {
        default:
          "bg-[#0D9488] text-white shadow-xs hover:bg-[#0F766E] dark:hover:bg-[#14B8A6]",
        brand:
          "bg-gradient-to-r from-[#0D9488] to-[#0284C7] text-white shadow-xs hover:from-[#0F766E] hover:to-[#0369A1] dark:hover:from-[#14B8A6] dark:hover:to-[#0EA5E9]",
        secondary:
          "bg-surface-muted text-ink border border-hairline hover:bg-slate-200/70 dark:hover:bg-zinc-800",
        outline:
          "border border-hairline bg-surface text-ink hover:bg-surface-muted",
        ghost:
          "text-ink-secondary hover:bg-surface-muted hover:text-ink",
        link: "text-[#0D9488] dark:text-[#2DD4BF] underline-offset-4 hover:underline",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 rounded-md px-3 text-xs",
        lg: "h-11 rounded-lg px-5 text-sm",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export function Button({ className, variant, size, type = "button", ...props }: ButtonProps) {
  return (
    <button
      type={type}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}
