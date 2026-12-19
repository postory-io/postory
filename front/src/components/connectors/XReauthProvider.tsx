"use client";

import { useEffect, useState } from "react";

import { setXReauthHandler } from "@/services/api";
import { XReauthDialogs } from "@/components/providers/lazyRootDialogs";
import { useOpenedOnce } from "@/hooks/useOpenedOnce";

interface XReauthProviderProps {
  children: React.ReactNode;
}

/**
 * Mount once around the authenticated app. Registers a global handler with the
 * API client so any 409 `x_reauth_required` response (a legacy OAuth 1.0a X
 * connection blocked by the OAuth 2.0 migration) opens this reconnect modal —
 * no per-call-site wiring. "Reconnect X" launches the standard OAuth 2.0 connect
 * flow (`reconnectChannel`), which upgrades the existing connection row in
 * place. The modal loads on its first open (XReauthDialogs).
 */
export function XReauthProvider({ children }: XReauthProviderProps) {
  const [open, setOpen] = useState(false);
  const mounted = useOpenedOnce(open);

  useEffect(() => {
    setXReauthHandler(() => setOpen(true));
    return () => setXReauthHandler(null);
  }, []);

  return (
    <>
      {children}
      {mounted && (
        <XReauthDialogs open={open} onOpenChange={setOpen} />
      )}
    </>
  );
}
