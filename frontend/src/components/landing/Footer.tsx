import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import { AutoTriageLogo } from "@/components/brand/AutoTriageLogo";

export function Footer() {
  return (
    <footer className="bg-canvas">
      <div className="mx-auto flex max-w-6xl flex-col gap-6 px-4 py-10 sm:px-6 md:flex-row md:items-center md:justify-between lg:px-8">
        <div className="flex flex-col gap-1.5">
          <Link
            to="/"
            aria-label="AutoTriage Repro Factory"
            className="inline-flex w-fit items-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/50"
          >
            <AutoTriageLogo variant="full" size="sm" showBadge badgeLabel="REPRO FACTORY" />
          </Link>
          <p className="text-xs text-ink-muted">
            Fábrica autônoma de triagem e reprodução determinística de bugs E2E · 100% Free Tier.
          </p>
        </div>

        <nav aria-label="Links do rodapé" className="flex flex-wrap items-center gap-5 text-xs">
          <Link
            to="/app"
            className="font-medium text-ink-secondary transition-colors hover:text-ink"
          >
            Workspace Demo
          </Link>
          <a
            href="/docs"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 font-mono text-ink-secondary transition-colors hover:text-ink"
          >
            Swagger /docs
            <ExternalLink className="h-3 w-3" />
          </a>
          <a
            href="/health"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 font-mono text-ink-secondary transition-colors hover:text-ink"
          >
            /health
            <ExternalLink className="h-3 w-3" />
          </a>
          <a
            href="https://github.com/Marcus-luz/autotriage-repro-factory"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 font-medium text-ink-secondary transition-colors hover:text-ink"
          >
            GitHub
            <ExternalLink className="h-3 w-3" />
          </a>
        </nav>
      </div>
    </footer>
  );
}
