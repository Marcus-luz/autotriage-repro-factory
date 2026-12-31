import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  DEFAULT_TENANT_ID,
  fetchWorkspaces,
  getStoredTenantId,
  TENANT_STORAGE_KEY,
  type WorkspaceSummary,
} from "@/lib/api";

const FALLBACK_WORKSPACES: WorkspaceSummary[] = [
  {
    tenant_id: "default",
    name: "Acme E-commerce",
    plan: "Pro",
    isolation_model: "Pool",
    description:
      "Workspace principal de demonstração para o fluxo de e-commerce e triagem automatizada.",
    runs_count: 0,
    confirmed_count: 0,
    duplicate_count: 0,
    total_tokens: 0,
    created_at: "",
  },
  {
    tenant_id: "fintech-sandbox",
    name: "PampaPay Fintech",
    plan: "Enterprise",
    isolation_model: "Bridge",
    description: "Ambiente regulado com isolamento Bridge e telemetria dedicada de auditoria.",
    runs_count: 0,
    confirmed_count: 0,
    duplicate_count: 0,
    total_tokens: 0,
    created_at: "",
  },
  {
    tenant_id: "demo-qa",
    name: "Demo QA Lab",
    plan: "Starter",
    isolation_model: "Pool",
    description: "Laboratório aberto de QA para validação rápida em Free Tier LLM.",
    runs_count: 0,
    confirmed_count: 0,
    duplicate_count: 0,
    total_tokens: 0,
    created_at: "",
  },
];

const SAFE_TENANT_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export function sanitizeTenantSlug(value: string | null | undefined): string {
  const cleaned = (value ?? "").trim().toLowerCase();
  if (!cleaned || !SAFE_TENANT_RE.test(cleaned)) {
    return DEFAULT_TENANT_ID;
  }
  return cleaned;
}

interface TenantContextValue {
  tenantId: string;
  setTenantId: (nextTenantId: string) => void;
  workspaces: WorkspaceSummary[];
  activeWorkspace: WorkspaceSummary;
  loadingWorkspaces: boolean;
  refreshWorkspaces: () => Promise<void>;
}

const TenantContext = createContext<TenantContextValue | null>(null);

export function TenantProvider({ children }: { children: ReactNode }) {
  const [tenantId, setTenantIdState] = useState<string>(() =>
    sanitizeTenantSlug(getStoredTenantId()),
  );
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>(FALLBACK_WORKSPACES);
  const [loadingWorkspaces, setLoadingWorkspaces] = useState(true);

  useEffect(() => {
    try {
      window.localStorage.setItem(TENANT_STORAGE_KEY, tenantId);
    } catch {
      // Ignore storage errors in restricted environments.
    }
  }, [tenantId]);

  const refreshWorkspaces = useCallback(async () => {
    try {
      const items = await fetchWorkspaces();
      if (items.length > 0) {
        setWorkspaces(items);
      }
    } catch {
      // Preserve fallback workspace descriptors when API is temporarily unreachable.
    } finally {
      setLoadingWorkspaces(false);
    }
  }, []);

  useEffect(() => {
    void refreshWorkspaces();
  }, [refreshWorkspaces]);

  const setTenantId = useCallback((nextTenantId: string) => {
    const sanitized = sanitizeTenantSlug(nextTenantId);
    try {
      window.localStorage.setItem(TENANT_STORAGE_KEY, sanitized);
    } catch {
      // Ignore storage write errors.
    }
    setTenantIdState(sanitized);
  }, []);

  const activeWorkspace = useMemo<WorkspaceSummary>(() => {
    const found = workspaces.find((ws) => ws.tenant_id === tenantId);
    if (found) return found;
    return {
      tenant_id: tenantId,
      name: tenantId,
      plan: "Starter",
      isolation_model: "Pool",
      description: "Workspace ativo selecionado.",
      runs_count: 0,
      confirmed_count: 0,
      duplicate_count: 0,
      total_tokens: 0,
      created_at: "",
    };
  }, [workspaces, tenantId]);

  const value = useMemo<TenantContextValue>(
    () => ({
      tenantId,
      setTenantId,
      workspaces,
      activeWorkspace,
      loadingWorkspaces,
      refreshWorkspaces,
    }),
    [tenantId, setTenantId, workspaces, activeWorkspace, loadingWorkspaces, refreshWorkspaces],
  );

  return <TenantContext.Provider value={value}>{children}</TenantContext.Provider>;
}

export function useTenant(): TenantContextValue {
  const ctx = useContext(TenantContext);
  if (!ctx) {
    throw new Error("useTenant deve ser utilizado dentro de um TenantProvider.");
  }
  return ctx;
}
