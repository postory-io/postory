import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { connectDiscord, getDiscordAuthUrl } from "@/services/discord";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** The Discord tile: a popup where the user adds Postory's bot to a server they manage. */
export const DISCORD_CONNECT_CONFIG = {
  discord: {
    label: "Discord",
    title: { id: "connectors.drawer.discord.title", defaultMessage: "Connect Discord" },
    connectLabel: { id: "connectors.drawer.discord.connect", defaultMessage: "Add to Discord" },
    description: {
      id: "connectors.drawer.discord.description",
      defaultMessage: "Add Postory's bot to a server you manage to publish and schedule messages in its channels.",
    },
    loginUrl: "https://discord.com/login",
    messageType: "discord_oauth_callback",
    popupName: "discord_oauth",
    permissions: [
      {
        title: { id: "connectors.drawer.discord.perm_server.title", defaultMessage: "Server details" },
        detail: {
          id: "connectors.drawer.discord.perm_server.detail",
          defaultMessage: "its name, icon and member count, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.discord.perm_channels.title", defaultMessage: "Channels" },
        detail: {
          id: "connectors.drawer.discord.perm_channels.detail",
          defaultMessage: "list the channels the bot can post in, so you can pick where each post goes.",
        },
      },
      {
        title: { id: "connectors.drawer.discord.perm_messages.title", defaultMessage: "Messages" },
        detail: {
          id: "connectors.drawer.discord.perm_messages.detail",
          defaultMessage: "send, edit and delete the messages you publish from Postory.",
        },
      },
    ],
    getAuthUrl: getDiscordAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectDiscord(code, state, entryPoint) };
    },
  },
} satisfies Record<"discord", PlatformConnectConfig>;
