import { useEffect, useState } from "react";
import { ArchitectureSection } from "@/components/landing/ArchitectureSection";
import { Footer } from "@/components/landing/Footer";
import { HeroSection } from "@/components/landing/HeroSection";
import { HowItWorksSection } from "@/components/landing/HowItWorksSection";
import { Navbar } from "@/components/landing/Navbar";
import { PricingSection } from "@/components/landing/PricingSection";
import { ProofMetricsStrip } from "@/components/landing/ProofMetricsStrip";
import { type EvalsLatestResponse, fetchLatestEvals, warmupBackend } from "@/lib/api";

export function LandingPage() {
  const [evals, setEvals] = useState<EvalsLatestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void warmupBackend(controller.signal);

    fetchLatestEvals(controller.signal)
      .then((data) => {
        setEvals(data);
        setError(null);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Falha ao carregar benchmark.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, []);

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <Navbar />
      <main>
        <HeroSection />
        <ProofMetricsStrip evals={evals} loading={loading} error={error} />
        <HowItWorksSection />
        <ArchitectureSection />
        <PricingSection />
      </main>
      <Footer />
    </div>
  );
}
