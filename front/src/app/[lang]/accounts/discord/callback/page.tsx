"use client";

import { Suspense } from "react";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { OAuthConnectCallback } from "@/components/connectors/OAuthConnectCallback";
import { connectDiscord } from "@/services/discord";

export default function DiscordCallbackPage() {
  return (
    <Suspense fallback={<ConnectingFrame platform="Discord" />}>
      <OAuthConnectCallback
        type="discord_oauth_callback"
        network="discord"
        platform="Discord"
        connect={connectDiscord}
        failed={{ id: "connectors.discord.failed", defaultMessage: "Discord was not connected. Try connecting again." }}
        connected={{ id: "connectors.discord.connected", defaultMessage: "Discord connected." }}
      />
    </Suspense>
  );
}
