"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectYouTube } from "@/services/youtube";

export default function YouTubeCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="YouTube" />}>
      <OAuthConnectCallback
        type="youtube_oauth_callback"
        network="youtube"
        platform="YouTube"
        connect={connectYouTube}
        failed={{ id: "connectors.youtube.failed", defaultMessage: "YouTube was not connected. Try connecting again." }}
        connected={{ id: "connectors.youtube.connected", defaultMessage: "YouTube connected." }}
      />
    </Suspense>
  );
}
