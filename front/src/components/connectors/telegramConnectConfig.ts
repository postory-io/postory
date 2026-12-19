import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";

/**
 * The Telegram tile. No OAuth: the user adds Postory's bot to a
 * channel or group in Telegram and the bot's webhook finishes the connect, so
 * its drawer is `TelegramConnectModal` (`PlatformConnectModal` hands it over)
 * and `getAuthUrl` is never reached.
 */
export const TELEGRAM_CONNECT_CONFIG = {
  telegram: {
    label: "Telegram",
    title: { id: "connectors.drawer.telegram.title", defaultMessage: "Connect Telegram" },
    connectLabel: { id: "connectors.drawer.telegram.title", defaultMessage: "Connect Telegram" },
    description: {
      id: "connectors.drawer.telegram.description",
      defaultMessage: "Post to your Telegram channel or group through Postory's bot.",
    },
    hint: { id: "connectors.drawer.telegram.hint", defaultMessage: "Channels and groups, through Postory's bot." },
    loginUrl: "https://web.telegram.org/",
    messageType: "telegram_connect",
    popupName: "telegram_connect",
    permissions: [],
    getAuthUrl: () => Promise.reject(new Error("Telegram connects through its bot, with no authorization URL")),
  },
} satisfies Record<"telegram", PlatformConnectConfig>;
