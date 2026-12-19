import type { Metadata } from "next";

import { SITE_URL } from "@/edition/site";

/** Every page's head until it says its own. An install is its owner's: no search engine is asked in. */
export const siteMetadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: "Postory", template: "%s | Postory" },
  description: "Plan, write and publish social media posts with AI.",
  robots: { index: false, follow: false },
  appleWebApp: { title: "Postory" },
};
