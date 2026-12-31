const DASH_SEQUENCE_RE = /\s*[\u2013\u2014]+\s*/g;

export function normalizeUiCopy(value: string): string {
  return value.replace(DASH_SEQUENCE_RE, ": ").trim();
}

export function formatTokens(value: number): string {
  return new Intl.NumberFormat("pt-BR").format(Math.max(0, Math.round(value)));
}

export function formatBytes(bytes: number): string {
  if (bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(2)} MB`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "N/D";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(parsed);
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "N/D";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;

  const diffSeconds = Math.round((Date.now() - parsed.getTime()) / 1000);
  if (diffSeconds < 10) return "agora";
  if (diffSeconds < 60) return `há ${diffSeconds}s`;

  const diffMinutes = Math.floor(diffSeconds / 60);
  if (diffMinutes < 60) return `há ${diffMinutes} min`;

  const diffHours = Math.floor(diffMinutes / 60);
  if (diffHours < 24) return `há ${diffHours} h`;

  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 30) return `há ${diffDays} d`;

  return new Intl.DateTimeFormat("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
  }).format(parsed);
}
