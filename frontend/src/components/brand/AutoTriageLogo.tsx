import { useId } from "react";
import { cn } from "@/lib/utils";

export type AutoTriageLogoVariant = "mark" | "full";
export type AutoTriageLogoSize = "sm" | "md" | "lg";
export type AutoTriageLogoTone = "auto" | "dark";

export interface AutoTriageLogoProps {
  variant?: AutoTriageLogoVariant;
  size?: AutoTriageLogoSize;
  tone?: AutoTriageLogoTone;
  showBadge?: boolean;
  badgeLabel?: string;
  hideBadgeOnMobile?: boolean;
  compactBadge?: boolean;
  className?: string;
  iconClassName?: string;
}

const SIZE_CONFIG: Record<
  AutoTriageLogoSize,
  {
    gap: string;
    icon: string;
    wordmark: string;
    badge: string;
  }
> = {
  sm: {
    gap: "gap-2",
    icon: "h-7 w-7",
    wordmark: "text-sm",
    badge: "px-1.5 py-0.5 text-[9px]",
  },
  md: {
    gap: "gap-2.5",
    icon: "h-8 w-8",
    wordmark: "text-[16px]",
    badge: "px-1.5 py-0.5 text-[9.5px]",
  },
  lg: {
    gap: "gap-2.5",
    icon: "h-9 w-9",
    wordmark: "text-[18.5px]",
    badge: "px-2 py-0.5 text-[10px]",
  },
};

const TRIANGLE_ORBIT_PATH =
  "M 26.11 13.20 A 6.8 6.8 0 0 1 37.89 13.20 L 54.86 42.60 A 6.8 6.8 0 0 1 48.97 52.80 L 15.03 52.80 A 6.8 6.8 0 0 1 9.14 42.60 Z";

const PLAY_ICON_PATH =
  "M 27.4 30.2 C 27.4 28.6 29.1 27.6 30.5 28.4 L 38.9 33.4 C 40.3 34.2 40.3 36.2 38.9 37.0 L 30.5 42.0 C 29.1 42.8 27.4 41.8 27.4 40.2 Z";

function AutoTriageMarkSvg({ className }: { className?: string }) {
  const rawId = useId();
  const uid = rawId.replace(/[^a-zA-Z0-9_-]/g, "");

  const gradPrimaryId = `at-grad-primary-${uid}`;
  const gradOrbitId = `at-grad-orbit-${uid}`;
  const clipTopId = `at-clip-top-${uid}`;
  const clipBottomId = `at-clip-bottom-${uid}`;
  const maskOrbitAId = `at-mask-orbit-a-${uid}`;
  const maskTriId = `at-mask-tri-${uid}`;
  const maskOrbitBId = `at-mask-orbit-b-${uid}`;

  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      data-brand-logo="autotriage"
      aria-hidden="true"
      className={cn("shrink-0", className)}
    >
      <defs>
        <linearGradient id={gradPrimaryId} x1="10" y1="8" x2="54" y2="56" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0D9488" />
          <stop offset="55%" stopColor="#0891B2" />
          <stop offset="100%" stopColor="#0284C7" />
        </linearGradient>

        <linearGradient id={gradOrbitId} x1="8" y1="52" x2="56" y2="14" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0284C7" />
          <stop offset="50%" stopColor="#0891B2" />
          <stop offset="100%" stopColor="#0D9488" />
        </linearGradient>

        <clipPath id={clipTopId}>
          <rect x="0" y="0" width="64" height="35" />
        </clipPath>
        <clipPath id={clipBottomId}>
          <rect x="0" y="35" width="64" height="29" />
        </clipPath>

        {/* Orbit A (+32 deg): Triangle passes over on top half; Orbit B passes over on bottom half */}
        <mask id={maskOrbitAId} maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
          <rect x="0" y="0" width="64" height="64" fill="#FFFFFF" />
          <g clipPath={`url(#${clipTopId})`}>
            <path d={TRIANGLE_ORBIT_PATH} stroke="#000000" strokeWidth="9.0" strokeLinejoin="round" />
          </g>
          <g clipPath={`url(#${clipBottomId})`}>
            <ellipse
              cx="32"
              cy="34.8"
              rx="23.8"
              ry="10.2"
              transform="rotate(-32 32 34.8)"
              stroke="#000000"
              strokeWidth="8.8"
            />
          </g>
        </mask>

        {/* Primary Upright Rounded Triangle: diagonal orbits pass over on lower crossings + hollow ring node cutout */}
        <mask id={maskTriId} maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
          <rect x="0" y="0" width="64" height="64" fill="#FFFFFF" />
          <g clipPath={`url(#${clipBottomId})`}>
            <ellipse
              cx="32"
              cy="34.8"
              rx="23.8"
              ry="10.2"
              transform="rotate(32 32 34.8)"
              stroke="#000000"
              strokeWidth="8.8"
            />
            <ellipse
              cx="32"
              cy="34.8"
              rx="23.8"
              ry="10.2"
              transform="rotate(-32 32 34.8)"
              stroke="#000000"
              strokeWidth="8.8"
            />
          </g>
          <circle cx="41.6" cy="19.6" r="4.9" fill="#000000" />
        </mask>

        {/* Orbit B (-32 deg): Triangle and Orbit A pass over on top half */}
        <mask id={maskOrbitBId} maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
          <rect x="0" y="0" width="64" height="64" fill="#FFFFFF" />
          <g clipPath={`url(#${clipTopId})`}>
            <path d={TRIANGLE_ORBIT_PATH} stroke="#000000" strokeWidth="9.0" strokeLinejoin="round" />
            <ellipse
              cx="32"
              cy="34.8"
              rx="23.8"
              ry="10.2"
              transform="rotate(32 32 34.8)"
              stroke="#000000"
              strokeWidth="8.8"
            />
          </g>
        </mask>
      </defs>

      {/* Orbital Loop 1 (Diagonal +32 deg) */}
      <ellipse
        cx="32"
        cy="34.8"
        rx="23.8"
        ry="10.2"
        transform="rotate(32 32 34.8)"
        stroke={`url(#${gradOrbitId})`}
        strokeWidth="5.2"
        mask={`url(#${maskOrbitAId})`}
      />

      {/* Orbital Loop 2 (Primary Upright Rounded Triangle) */}
      <path
        d={TRIANGLE_ORBIT_PATH}
        stroke={`url(#${gradPrimaryId})`}
        strokeWidth="5.2"
        strokeLinecap="round"
        strokeLinejoin="round"
        mask={`url(#${maskTriId})`}
      />

      {/* Orbital Loop 3 (Diagonal -32 deg) */}
      <ellipse
        cx="32"
        cy="34.8"
        rx="23.8"
        ry="10.2"
        transform="rotate(-32 32 34.8)"
        stroke={`url(#${gradPrimaryId})`}
        strokeWidth="5.2"
        mask={`url(#${maskOrbitBId})`}
      />

      {/* Hollow Orbital Telemetry Node on Upper-Right Triangle Arc */}
      <circle
        cx="41.6"
        cy="19.6"
        r="3.4"
        stroke={`url(#${gradPrimaryId})`}
        strokeWidth="2.8"
        fill="none"
      />

      {/* Solid Central Deterministic Play Symbol */}
      <path d={PLAY_ICON_PATH} fill={`url(#${gradPrimaryId})`} />
    </svg>
  );
}

export function AutoTriageLogo({
  variant = "full",
  size = "md",
  tone = "auto",
  showBadge = false,
  badgeLabel = "REPRO FACTORY",
  hideBadgeOnMobile = false,
  compactBadge = false,
  className,
  iconClassName,
}: AutoTriageLogoProps) {
  const styles = SIZE_CONFIG[size];
  const isForcedDark = tone === "dark";

  if (variant === "mark") {
    return (
      <span className={cn("inline-flex shrink-0 items-center justify-center", className)}>
        <AutoTriageMarkSvg className={cn(styles.icon, iconClassName)} />
      </span>
    );
  }

  const wordmarkEl = (
    <span
      className={cn("inline-flex items-baseline font-bold tracking-tight leading-none", styles.wordmark)}
    >
      <span className={isForcedDark ? "text-[#FAFAFA]" : "text-[#09090B] dark:text-[#FAFAFA]"}>
        Auto
      </span>
      <span className={isForcedDark ? "text-[#14B8A6]" : "text-[#0D9488] dark:text-[#14B8A6]"}>
        Triage
      </span>
    </span>
  );

  const badgeEl = showBadge ? (
    <span
      className={cn(
        "items-center rounded-md font-mono font-semibold uppercase tracking-wider leading-none whitespace-nowrap",
        isForcedDark
          ? "bg-zinc-800 text-zinc-300"
          : "bg-slate-200/80 text-slate-700 dark:bg-zinc-800 dark:text-zinc-300",
        hideBadgeOnMobile ? "hidden sm:inline-flex" : "inline-flex",
        styles.badge,
      )}
    >
      {badgeLabel}
    </span>
  ) : null;

  if (compactBadge && showBadge) {
    return (
      <span className={cn("inline-flex min-w-0 items-center", styles.gap, className)}>
        <AutoTriageMarkSvg className={cn(styles.icon, iconClassName)} />
        <span className="flex min-w-0 flex-col items-start gap-1">
          {wordmarkEl}
          {badgeEl}
        </span>
      </span>
    );
  }

  return (
    <span className={cn("inline-flex min-w-0 items-center", styles.gap, className)}>
      <AutoTriageMarkSvg className={cn(styles.icon, iconClassName)} />
      {wordmarkEl}
      {badgeEl}
    </span>
  );
}
