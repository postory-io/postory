import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { YouTubeConnectNote } from "@/components/connectors/YouTubeLegalNote";
import { connectYouTube, getYouTubeAuthUrl } from "@/services/youtube";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

/** The YouTube tile's drawer: a popup Google consent like Pinterest's. */
export const YOUTUBE_CONNECT_CONFIG = {
  youtube: {
    label: "YouTube",
    authorizeOn: "Google",
    title: { id: "connectors.drawer.youtube.title", defaultMessage: "Connect YouTube" },
    connectLabel: { id: "connectors.drawer.youtube.connect", defaultMessage: "Continue with Google" },
    signInBrand: "google",
    description: {
      id: "connectors.drawer.youtube.description",
      defaultMessage: "Sign in with Google and pick your channel to upload and schedule videos from Postory.",
    },
    hint: { id: "connectors.hint.youtube", defaultMessage: "The Google account needs a YouTube channel." },
    LegalNote: YouTubeConnectNote,
    loginUrl: "https://accounts.google.com/",
    messageType: "youtube_oauth_callback",
    popupName: "youtube_oauth",
    permissions: [
      // What the code reads and keeps (connectors/youtube.py, youtube_publish.py, youtube_data.py; privacy §14k).
      {
        title: { id: "connectors.drawer.youtube.perm_channel.title", defaultMessage: "Channel details" },
        detail: {
          id: "connectors.drawer.youtube.perm_channel.detail",
          defaultMessage: "your channel's ID, name, handle, picture and subscriber count, to show which channel is connected.",
        },
      },
      {
        title: { id: "connectors.drawer.youtube.perm_upload.title", defaultMessage: "Video uploads" },
        detail: {
          id: "connectors.drawer.youtube.perm_upload.detail",
          defaultMessage:
            "upload the videos and covers you publish from Postory, only when you do it, and check their processing and whether your channel can post videos over 15 minutes.",
        },
      },
      {
        title: { id: "connectors.drawer.youtube.perm_account.title", defaultMessage: "Google account ID" },
        detail: {
          id: "connectors.drawer.youtube.perm_account.detail",
          defaultMessage: "to revoke Postory's access when you disconnect.",
        },
      },
    ],
    getAuthUrl: getYouTubeAuthUrl,
    parseCallback: (data, entryPoint) => {
      const code = str(data.code);
      const state = str(data.state);
      if (!data.error && code && !state) return { ok: false, denied: false, reason: "missing_state" };
      if (data.error || !code || !state) return { ok: false, denied: Boolean(data.error) };
      return { ok: true, connect: () => connectYouTube(code, state, entryPoint) };
    },
  },
} satisfies Record<"youtube", PlatformConnectConfig>;
