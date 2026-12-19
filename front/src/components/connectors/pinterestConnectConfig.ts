import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { connectPinterest, getPinterestAuthUrl } from "@/services/pinterest";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** The Pinterest tile's drawer: a popup OAuth like TikTok's. */
export const PINTEREST_CONNECT_CONFIG = {
  pinterest: {
    label: "Pinterest",
    title: { id: "connectors.drawer.pinterest.title", defaultMessage: "Connect Pinterest" },
    connectLabel: { id: "connectors.drawer.pinterest.connect", defaultMessage: "Connect with Pinterest" },
    description: {
      id: "connectors.drawer.pinterest.description",
      defaultMessage: "Connect your Pinterest account to publish and schedule Pins from Postory.",
    },
    loginUrl: "https://www.pinterest.com/login/",
    messageType: "pinterest_oauth_callback",
    popupName: "pinterest_oauth",
    permissions: [
      {
        title: { id: "connectors.drawer.pinterest.perm_profile.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.pinterest.perm_profile.detail",
          defaultMessage: "your username, profile picture and follower count, to set up and identify your channel.",
        },
      },
      {
        title: { id: "connectors.drawer.pinterest.perm_boards.title", defaultMessage: "Boards" },
        detail: {
          id: "connectors.drawer.pinterest.perm_boards.detail",
          defaultMessage: "list your boards so you can pick where each Pin goes, and create a board when you ask.",
        },
      },
      {
        title: { id: "connectors.drawer.pinterest.perm_pins.title", defaultMessage: "Pins" },
        detail: {
          id: "connectors.drawer.pinterest.perm_pins.detail",
          defaultMessage: "create and delete Pins you publish from Postory, and read your Pins' results.",
        },
      },
    ],
    getAuthUrl: getPinterestAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectPinterest(code, state, entryPoint) };
    },
  },
} satisfies Record<"pinterest", PlatformConnectConfig>;
