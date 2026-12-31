import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronUp,
  Loader2,
  Play,
  Sparkles,
} from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { StatusBadge } from "@/components/app/StatusBadge";
import { useTenant } from "@/components/tenant-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  createReport,
  fetchHealth,
  fetchPresets,
  type PresetScenario,
} from "@/lib/api";
import { normalizeUiCopy } from "@/lib/format";
import { cn } from "@/lib/utils";

function matchPresetByQuery(presets: PresetScenario[], rawQuery: string): PresetScenario | null {
  const normalized = rawQuery.trim().toLowerCase();
  if (!normalized) return null;
  const exact = presets.find((item) => item.id.toLowerCase() === normalized);
  if (exact) return exact;
  return presets.find((item) => item.id.toLowerCase().startsWith(`${normalized}-`)) ?? null;
}

export function NewInvestigationPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { tenantId, activeWorkspace, refreshWorkspaces } = useTenant();

  const [presets, setPresets] = useState<PresetScenario[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState<string | null>(null);
  const [rawReport, setRawReport] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [defaultTargetUrl, setDefaultTargetUrl] = useState("http://127.0.0.1:3000");
  const [showAdvancedUrl, setShowAdvancedUrl] = useState(false);

  const [loadingPresets, setLoadingPresets] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const appliedPresetQueryRef = useRef<string | null>(null);
  const presetQuery = searchParams.get("preset")?.trim().toLowerCase() ?? "";

  useEffect(() => {
    const controller = new AbortController();

    Promise.all([
      fetchPresets(tenantId, controller.signal),
      fetchHealth(controller.signal).catch(() => null),
    ])
      .then(([presetList, healthData]) => {
        if (controller.signal.aborted) return;
        setPresets(presetList);
        if (healthData?.target_app_url) {
          setDefaultTargetUrl(healthData.target_app_url);
        }
      })
      .catch(() => {
        // Keep form operational even if presets fail to load.
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingPresets(false);
        }
      });

    return () => controller.abort();
  }, [tenantId]);

  useEffect(() => {
    if (!presetQuery || presets.length === 0) return;
    if (appliedPresetQueryRef.current === presetQuery) return;
    const matched = matchPresetByQuery(presets, presetQuery);
    if (!matched) return;
    appliedPresetQueryRef.current = presetQuery;
    setSelectedPresetId(matched.id);
    setRawReport(matched.raw_report);
    setSubmitError(null);
  }, [presetQuery, presets]);

  const selectedPreset = presets.find((item) => item.id === selectedPresetId) ?? null;

  function handleSelectPreset(preset: PresetScenario) {
    setSelectedPresetId(preset.id);
    setRawReport(preset.raw_report);
    setSubmitError(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanedReport = rawReport.trim();
    if (!cleanedReport) {
      setSubmitError("Informe o relato do bug antes de iniciar a investigação.");
      return;
    }

    setSubmitting(true);
    setSubmitError(null);
    try {
      const created = await createReport(
        {
          raw_report: cleanedReport,
          target_url: targetUrl.trim() || null,
        },
        tenantId,
      );
      void refreshWorkspaces();
      navigate(`/app/runs/${created.report_id}`);
    } catch (err: unknown) {
      setSubmitError(
        err instanceof Error ? err.message : "Falha ao enfileirar a investigação na fábrica.",
      );
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 sm:px-6 lg:px-8">
      {/* Compact Focused Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Link
              to="/app"
              className="inline-flex items-center gap-1 text-xs font-medium text-ink-secondary transition-colors hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Overview
            </Link>
            <span className="text-ink-muted">/</span>
            <Badge variant="outline" className="font-mono text-[10.5px]">
              {activeWorkspace.name} ({tenantId})
            </Badge>
          </div>
          <h1 className="mt-1.5 text-xl font-semibold tracking-tight text-ink sm:text-2xl">
            Nova Investigação
          </h1>
          <p className="mt-0.5 text-xs text-ink-secondary sm:text-sm">
            Escolha um cenário canônico de validação ou descreva um relato livre para triagem e
            reprodução no sandbox.
          </p>
        </div>
      </div>

      {/* Top Block: 5 Compact Preset Cards */}
      <section aria-label="Cenários predefinidos" className="mt-4">
        <div className="mb-2 flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 font-mono text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
            <Sparkles className="h-3.5 w-3.5 text-[#0D9488] dark:text-[#2DD4BF]" />
            Cenários Canônicos (PDD)
          </span>
          {selectedPreset && (
            <button
              type="button"
              onClick={() => {
                setSelectedPresetId(null);
                setRawReport("");
              }}
              className="text-xs font-medium text-ink-muted transition-colors hover:text-ink cursor-pointer"
            >
              Limpar seleção
            </button>
          )}
        </div>

        {loadingPresets ? (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
            {[1, 2, 3, 4, 5].map((idx) => (
              <div
                key={idx}
                className="h-24 animate-pulse rounded-xl border border-hairline bg-surface-muted/50"
              />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
            {presets.map((preset) => {
              const active = preset.id === selectedPresetId;
              return (
                <button
                  key={preset.id}
                  type="button"
                  data-testid={`preset-card-${preset.id}`}
                  aria-pressed={active}
                  onClick={() => handleSelectPreset(preset)}
                  className={cn(
                    "group flex flex-col justify-between rounded-xl border p-3 text-left transition-all cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0D9488]/50",
                    active
                      ? "border-[#0D9488] bg-[#0D9488]/[0.06] ring-1 ring-[#0D9488]/25 dark:border-[#2DD4BF] dark:bg-[#0D9488]/18"
                      : "border-hairline bg-surface hover:border-zinc-400/70 hover:bg-surface-muted/40 dark:hover:border-zinc-600",
                  )}
                >
                  <div className="w-full">
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-mono text-[10.5px] font-medium text-ink-muted">
                        {preset.target_route}
                      </span>
                      {active && (
                        <Check className="h-3.5 w-3.5 shrink-0 text-[#0D9488] dark:text-[#2DD4BF]" />
                      )}
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-xs font-semibold leading-snug text-ink">
                      {normalizeUiCopy(preset.title)}
                    </p>
                  </div>

                  <div className="mt-2.5 pt-1">
                    <StatusBadge
                      status={preset.expected_status}
                      className="px-2 py-0 text-[9.5px]"
                    />
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {selectedPreset && (
          <p className="mt-2 rounded-lg border border-hairline bg-surface-muted/50 px-3 py-1.5 text-xs text-ink-secondary">
            <strong className="font-medium text-ink">Resultado esperado:</strong>{" "}
            {normalizeUiCopy(selectedPreset.expected_behavior)}
          </p>
        )}
      </section>

      {/* Main Focused Submission Form */}
      <Card className="mt-4">
        <CardContent className="pt-5">
          <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
            <div>
              <div className="flex items-center justify-between">
                <label htmlFor="bug-raw-report" className="text-xs font-semibold text-ink">
                  Relato de Bug
                </label>
                <span className="font-mono text-[11px] text-ink-muted tabular-nums">
                  {rawReport.length}/8000
                </span>
              </div>
              <textarea
                id="bug-raw-report"
                name="raw_report"
                rows={4}
                maxLength={8000}
                required
                value={rawReport}
                onChange={(event) => {
                  setRawReport(event.target.value);
                  if (submitError) setSubmitError(null);
                }}
                placeholder="Descreva o problema observado, a tela afetada e os passos executados pelo usuário..."
                className="mt-1.5 block w-full resize-y rounded-lg border border-hairline bg-canvas px-3.5 py-2.5 text-sm leading-relaxed text-ink placeholder:text-ink-muted focus:border-[#0D9488] focus:outline-none focus:ring-2 focus:ring-[#0D9488]/20"
              />
            </div>

            {/* Collapsible Optional target_url */}
            <div className="rounded-lg border border-hairline bg-surface-muted/30">
              <button
                type="button"
                onClick={() => setShowAdvancedUrl((prev) => !prev)}
                aria-expanded={showAdvancedUrl}
                className="flex w-full items-center justify-between px-3.5 py-2 text-left text-xs font-medium text-ink-secondary transition-colors hover:text-ink cursor-pointer"
              >
                <span>
                  URL da aplicação alvo (opcional, padrão:{" "}
                  <code className="text-ink">{defaultTargetUrl}</code>)
                </span>
                {showAdvancedUrl ? (
                  <ChevronUp className="h-3.5 w-3.5 shrink-0" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5 shrink-0" />
                )}
              </button>

              {showAdvancedUrl && (
                <div className="border-t border-hairline px-3.5 py-3">
                  <label htmlFor="bug-target-url" className="block text-xs font-medium text-ink">
                    Target App URL customizada
                  </label>
                  <input
                    id="bug-target-url"
                    type="url"
                    value={targetUrl}
                    onChange={(event) => setTargetUrl(event.target.value)}
                    placeholder={defaultTargetUrl}
                    className="mt-1.5 block w-full rounded-lg border border-hairline bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder:text-ink-muted focus:border-[#0D9488] focus:outline-none focus:ring-2 focus:ring-[#0D9488]/20"
                  />
                </div>
              )}
            </div>

            {submitError && (
              <div
                role="alert"
                className="rounded-lg border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-700 dark:text-red-300"
              >
                {submitError}
              </div>
            )}

            <div className="flex flex-col gap-3 border-t border-hairline pt-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs text-ink-muted">
                Destino:{" "}
                <strong className="font-medium text-ink">{activeWorkspace.name}</strong> · header{" "}
                <code className="text-ink-secondary">X-Tenant-ID: {tenantId}</code>
              </p>

              <Button
                type="submit"
                size="lg"
                data-testid="submit-investigation-btn"
                disabled={submitting || !rawReport.trim()}
                className="w-full sm:w-auto"
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Enfileirando...
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4" />
                    Iniciar Investigação
                  </>
                )}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
