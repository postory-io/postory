"use client";

import { useEffect, useState } from "react";

import { ReconnectDialog } from "@/components/providers/lazyRootDialogs";
import { setReconnectHandler, type ReconnectRequest } from "@/components/connectors/reconnect";
import { useOpenedOnce } from "@/hooks/useOpenedOnce";

/** The one place every Reconnect's connect flow mounts (`reconnectChannel`); its code loads on the first open. */
export function ReconnectHost() {
  const [request, setRequest] = useState<ReconnectRequest | null>(null);
  const mounted = useOpenedOnce(request !== null);
  useEffect(() => {
    setReconnectHandler(setRequest);
    return () => setReconnectHandler(null);
  }, []);
  return mounted ? <ReconnectDialog request={request} onClose={() => setRequest(null)} /> : null;
}
