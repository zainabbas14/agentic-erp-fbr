"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, Me, post, refreshSession, setAccessToken, TokenOut } from "./api";

interface AuthState {
  me: Me | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  startDemo: () => Promise<void>;
  signup: (input: { business_name: string; full_name: string; email: string; password: string }) => Promise<void>;
  acceptInvite: (input: { token: string; full_name?: string; password: string }) => Promise<void>;
  switchTenant: (tenantId: string) => Promise<void>;
  createTenant: (name: string) => Promise<void>;
  logout: (everywhere?: boolean) => Promise<void>;
  reload: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    setMe(await api<Me>("/me"));
  }, []);

  const adopt = useCallback(
    async (t: TokenOut) => {
      setAccessToken(t.access_token);
      await reload();
    },
    [reload],
  );

  useEffect(() => {
    // On first load, the refresh cookie (if any) restores the session.
    refreshSession()
      .then((ok) => (ok ? reload() : undefined))
      .catch(() => setMe(null))
      .finally(() => setLoading(false));
  }, [reload]);

  const value: AuthState = {
    me,
    loading,
    reload,
    login: async (email, password) => adopt(await post<TokenOut>("/auth/login", { email, password })),
    startDemo: async () => adopt(await post<TokenOut>("/demo/start")),
    signup: async (input) => adopt(await post<TokenOut>("/auth/signup", input)),
    acceptInvite: async (input) => adopt(await post<TokenOut>("/auth/accept-invite", input)),
    switchTenant: async (tenant_id) => adopt(await post<TokenOut>("/auth/switch-tenant", { tenant_id })),
    createTenant: async (name) => adopt(await post<TokenOut>("/tenants", { name })),
    logout: async (everywhere = false) => {
      // logout-all also bumps token_version server-side, killing every other device's session.
      await post(everywhere ? "/auth/logout-all" : "/auth/logout").catch(() => undefined);
      setAccessToken(null);
      setMe(null);
    },
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}

const isRole = (me: Me | null, ...roles: string[]) => !!me && roles.includes(me.role);

export const can = {
  writeMasters: (me: Me | null) => isRole(me, "owner", "accountant"),
  writeParties: (me: Me | null) => isRole(me, "owner", "accountant", "sales"),
  writeStock: (me: Me | null) => isRole(me, "owner", "accountant"),
  writeSales: (me: Me | null) => isRole(me, "owner", "accountant", "sales"),
  writePurchases: (me: Me | null) => isRole(me, "owner", "accountant"),
  finance: (me: Me | null) => isRole(me, "owner", "accountant"),
  manageTeam: (me: Me | null) => me?.role === "owner",
  viewAudit: (me: Me | null) => me?.role === "owner" || me?.role === "accountant",
  editBusiness: (me: Me | null) => me?.role === "owner",
};
