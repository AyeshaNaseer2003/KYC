import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { api, setUnauthorizedHandler, tokenStore } from "../api/client";

interface AuthState {
  token: string | null;
  username: string | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => tokenStore.get());
  const [username, setUsername] = useState<string | null>(null);

  const logout = useCallback(() => {
    tokenStore.clear();
    setToken(null);
    setUsername(null);
  }, []);

  // Any 401 from an authenticated call (expired token) logs the admin out.
  useEffect(() => setUnauthorizedHandler(logout), [logout]);

  useEffect(() => {
    if (!token) return;
    api
      .me()
      .then((me) => setUsername(me.username))
      .catch(() => logout());
  }, [token, logout]);

  const login = useCallback(async (user: string, password: string) => {
    const result = await api.login(user, password);
    tokenStore.set(result.access_token);
    setToken(result.access_token);
    setUsername(user);
  }, []);

  const value = useMemo(() => ({ token, username, login, logout }), [token, username, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>");
  return context;
}

/** Route guard for admin pages. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { token } = useAuth();
  const location = useLocation();
  if (!token) return <Navigate to="/admin/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}
