"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectMastodon } from "@/services/mastodon";

export default function MastodonCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="Mastodon" />}>
      <OAuthConnectCallback
        type="mastodon_oauth_callback"
        network="mastodon"
        platform="Mastodon"
        connect={connectMastodon}
        failed={{ id: "connectors.mastodon.failed", defaultMessage: "Mastodon was not connected. Try connecting again." }}
        connected={{ id: "connectors.mastodon.connected", defaultMessage: "Mastodon connected." }}
      />
    </Suspense>
  );
}
