import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { getGoogleBusinessAuthUrl } from "@/services/googleBusiness";

/**
 * The Google Business Profile tile's drawer. No `parseCallback`:
 * the launch leaves the tab, and its callback page
 * (`app/accounts/google_business/callback`) spends the code and asks which
 * locations to connect.
 */
export const GOOGLE_BUSINESS_CONNECT_CONFIG = {
  google_business: {
    label: "Google Business Profile",
    authorizeOn: "Google",
    title: { id: "connectors.drawer.google_business.title", defaultMessage: "Connect Google Business Profile" },
    description: {
      id: "connectors.drawer.google_business.description",
      defaultMessage: "Sign in with Google and pick the business locations to post to.",
    },
    hint: { id: "connectors.hint.google_business", defaultMessage: "You must own or manage the Business Profile." },
    connectLabel: { id: "connectors.drawer.google_business.connect", defaultMessage: "Continue with Google" },
    signInBrand: "google",
    loginUrl: "https://accounts.google.com/",
    messageType: "google_business_oauth_callback",
    popupName: "google_business_oauth",
    permissions: [
      {
        title: { id: "connectors.drawer.google_business.perm_locations.title", defaultMessage: "Business locations" },
        detail: {
          id: "connectors.drawer.google_business.perm_locations.detail",
          defaultMessage: "the names and addresses of the locations you manage, so you can pick where to post.",
        },
      },
      {
        title: { id: "connectors.drawer.google_business.perm_posts.title", defaultMessage: "Posts" },
        detail: {
          id: "connectors.drawer.google_business.perm_posts.detail",
          defaultMessage: "create and delete posts on your Business Profile, only when you do it in Postory.",
        },
      },
    ],
    getAuthUrl: getGoogleBusinessAuthUrl,
  },
} satisfies Record<"google_business", PlatformConnectConfig>;
