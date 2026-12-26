"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectSnapchat } from "@/services/snapchat";

export default function SnapchatCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="Snapchat" />}>
      <OAuthConnectCallback
        type="snapchat_oauth_callback"
        network="snapchat"
        platform="Snapchat"
        connect={connectSnapchat}
        failed={{ id: "connectors.snapchat.failed", defaultMessage: "Snapchat was not connected. Try connecting again." }}
        connected={{ id: "connectors.snapchat.connected", defaultMessage: "Snapchat connected." }}
      />
    </Suspense>
  );
}
