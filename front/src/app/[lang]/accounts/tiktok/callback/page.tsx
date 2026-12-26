"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectTikTok } from "@/services/connectors";

export default function TikTokCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="TikTok" />}>
      <OAuthConnectCallback
        type="tiktok_oauth_callback"
        network="tiktok"
        platform="TikTok"
        connect={connectTikTok}
        failed={{ id: "connectors.tiktok.failed", defaultMessage: "TikTok was not connected. Try connecting again." }}
        connected={{ id: "connectors.tiktok.connected", defaultMessage: "TikTok connected." }}
      />
    </Suspense>
  );
}
