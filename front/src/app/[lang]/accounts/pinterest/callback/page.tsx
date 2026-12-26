"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectPinterest } from "@/services/pinterest";

export default function PinterestCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="Pinterest" />}>
      <OAuthConnectCallback
        type="pinterest_oauth_callback"
        network="pinterest"
        platform="Pinterest"
        connect={connectPinterest}
        failed={{ id: "connectors.pinterest.failed", defaultMessage: "Pinterest was not connected. Try connecting again." }}
        connected={{ id: "connectors.pinterest.connected", defaultMessage: "Pinterest connected." }}
      />
    </Suspense>
  );
}
