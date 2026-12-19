import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { getFacebookAuthUrl, getInstagramAuthUrl } from "@/services/metaConnect";

/**
 * The Meta tiles' drawers: Instagram through a Facebook Page,
 * Instagram through its own login, and Facebook Pages. None has a
 * `parseCallback`: each launch leaves the tab, and its callback page
 * (`app/accounts/{instagram,facebook}/callback`) spends the code and asks which
 * account or Pages to connect.
 */

const CONTINUE_WITH_FACEBOOK = {
  id: "connectors.drawer.meta.continue_facebook",
  defaultMessage: "Continue with Facebook",
};

const PUBLISH_PERMISSION = {
  title: { id: "connectors.drawer.meta.perm_publish.title", defaultMessage: "Publish posts" },
  detail: {
    id: "connectors.drawer.meta.perm_publish.detail",
    defaultMessage: "create posts on your behalf, only when you publish or schedule one from Postory.",
  },
};

const ENGAGEMENT_PERMISSION = {
  title: { id: "connectors.drawer.meta.perm_engagement.title", defaultMessage: "Comments and insights" },
  detail: {
    id: "connectors.drawer.meta.perm_engagement.detail",
    defaultMessage: "read comments and post metrics, to show replies and results in Postory.",
  },
};

export const META_CONNECT_CONFIG = {
  instagram: {
    title: { id: "connectors.drawer.instagram.title", defaultMessage: "Connect Instagram via Facebook" },
    description: {
      id: "connectors.drawer.instagram.description",
      defaultMessage:
        "Sign in with Facebook and pick the Instagram account linked to your Page, to publish and schedule posts from Postory.",
    },
    label: "Instagram",
    authorizeOn: "Facebook",
    tileName: { id: "connectors.tile.instagram", defaultMessage: "Instagram (via Facebook)" },
    tileTag: { id: "connectors.tile.instagram_tag", defaultMessage: "via Facebook" },
    hint: {
      id: "connectors.hint.instagram",
      defaultMessage: "Must be a professional account (Business or Creator) linked to a Facebook Page.",
    },
    connectLabel: CONTINUE_WITH_FACEBOOK,
    popupName: "instagram_oauth",
    messageType: "instagram_oauth_callback",
    loginUrl: "https://www.facebook.com/login",
    permissions: [
      {
        title: { id: "connectors.drawer.instagram.perm_profile.title", defaultMessage: "Profile and Pages" },
        detail: {
          id: "connectors.drawer.instagram.perm_profile.detail",
          defaultMessage:
            "your Instagram username, name and picture, and the Facebook Pages you manage, to find the account and identify your channel.",
        },
      },
      PUBLISH_PERMISSION,
      ENGAGEMENT_PERMISSION,
    ],
    getAuthUrl: () => getInstagramAuthUrl("facebook_login"),
  },
  instagram_standalone: {
    title: { id: "connectors.drawer.instagram_standalone.title", defaultMessage: "Connect Instagram" },
    description: {
      id: "connectors.drawer.instagram_standalone.description",
      defaultMessage: "Sign in with Instagram to publish and schedule posts from Postory. No Facebook Page needed.",
    },
    label: "Instagram",
    tileName: { id: "connectors.tile.instagram_standalone", defaultMessage: "Instagram (Instagram login)" },
    tileTag: { id: "connectors.tile.instagram_standalone_tag", defaultMessage: "Instagram login" },
    hint: {
      id: "connectors.hint.instagram_standalone",
      defaultMessage: "Must be a professional account (Business or Creator).",
    },
    connectLabel: { id: "connectors.drawer.meta.continue_instagram", defaultMessage: "Continue with Instagram" },
    popupName: "instagram_login_oauth",
    messageType: "instagram_login_oauth_callback",
    loginUrl: "https://www.instagram.com/accounts/login/",
    permissions: [
      {
        title: { id: "connectors.drawer.instagram_standalone.perm_profile.title", defaultMessage: "Profile details" },
        detail: {
          id: "connectors.drawer.instagram_standalone.perm_profile.detail",
          defaultMessage: "your Instagram username, name and picture, to set up and identify your channel.",
        },
      },
      PUBLISH_PERMISSION,
      ENGAGEMENT_PERMISSION,
    ],
    getAuthUrl: () => getInstagramAuthUrl("instagram_login"),
  },
  facebook: {
    title: { id: "connectors.drawer.facebook.title", defaultMessage: "Connect Facebook Pages" },
    description: {
      id: "connectors.drawer.facebook.description",
      defaultMessage: "Sign in with Facebook and pick the Pages to publish and schedule posts to from Postory.",
    },
    label: "Facebook",
    tileName: { id: "connectors.tile.facebook", defaultMessage: "Facebook Page" },
    tileTag: { id: "connectors.tile.facebook_tag", defaultMessage: "Pages only" },
    hint: {
      id: "connectors.hint.facebook",
      defaultMessage: "Pages only — Meta lets apps post to Pages, not personal profiles.",
    },
    connectLabel: CONTINUE_WITH_FACEBOOK,
    popupName: "facebook_oauth",
    messageType: "facebook_oauth_callback",
    loginUrl: "https://www.facebook.com/login",
    permissions: [
      {
        title: { id: "connectors.drawer.facebook.perm_pages.title", defaultMessage: "Pages you manage" },
        detail: {
          id: "connectors.drawer.facebook.perm_pages.detail",
          defaultMessage: "their names and pictures, so you pick which ones to connect.",
        },
      },
      PUBLISH_PERMISSION,
      ENGAGEMENT_PERMISSION,
    ],
    getAuthUrl: getFacebookAuthUrl,
  },
} satisfies Record<"instagram" | "instagram_standalone" | "facebook", PlatformConnectConfig>;
