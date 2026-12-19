"use client";

import { Suspense } from "react";

import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { GoogleBusinessCallbackView } from "@/components/connectors/google/GoogleBusinessCallbackView";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";

export default function GoogleBusinessCallbackPage() {
  // useSearchParams() needs a Suspense boundary outside (protected)'s layout.
  return (
    <Suspense fallback={<ConnectingFrame platform={PLATFORM_CONNECT_CONFIG.google_business.label} />}>
      <GoogleBusinessCallbackView />
    </Suspense>
  );
}
