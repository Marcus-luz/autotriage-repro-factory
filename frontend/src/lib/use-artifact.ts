import { useEffect, useState } from "react";
import { fetchArtifactBlob, fetchArtifactText } from "@/lib/api";

export interface ArtifactBlobState {
  objectUrl: string | null;
  loading: boolean;
  error: string | null;
}

export function useArtifactObjectUrl(
  url: string | null,
  tenantId: string,
  enabled = true,
): ArtifactBlobState {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled || !url) {
      setObjectUrl(null);
      setLoading(false);
      setError(null);
      return;
    }

    let disposed = false;
    let createdUrl: string | null = null;
    const controller = new AbortController();

    setLoading(true);
    setError(null);
    setObjectUrl(null);

    fetchArtifactBlob(url, tenantId, controller.signal)
      .then((blob) => {
        if (disposed || controller.signal.aborted) return;
        createdUrl = URL.createObjectURL(blob);
        setObjectUrl(createdUrl);
      })
      .catch((err: unknown) => {
        if (disposed || controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Falha ao carregar artefato binário.");
      })
      .finally(() => {
        if (!disposed && !controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      disposed = true;
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [url, tenantId, enabled]);

  return { objectUrl, loading, error };
}

export interface ArtifactTextState {
  content: string | null;
  loading: boolean;
  error: string | null;
}

export function useArtifactText(
  url: string | null,
  tenantId: string,
  enabled = true,
): ArtifactTextState {
  const [content, setContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled || !url) {
      setContent(null);
      setLoading(false);
      setError(null);
      return;
    }

    let disposed = false;
    const controller = new AbortController();

    setLoading(true);
    setError(null);

    fetchArtifactText(url, tenantId, controller.signal)
      .then((text) => {
        if (disposed || controller.signal.aborted) return;
        setContent(text);
      })
      .catch((err: unknown) => {
        if (disposed || controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Falha ao carregar texto do artefato.");
      })
      .finally(() => {
        if (!disposed && !controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      disposed = true;
      controller.abort();
    };
  }, [url, tenantId, enabled]);

  return { content, loading, error };
}
