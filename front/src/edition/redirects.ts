import type { NextConfig } from "next";

import { localeRedirects } from "../../locale-routing";

/**
 * This edition has no public site: it starts at the sign-in page, which sends a signed-in reader on to the app.
 * The rest are the index pages letters, notifications and AI tools name; their screens live in Settings and at /app.
 */
export async function redirects(): Promise<Awaited<ReturnType<NonNullable<NextConfig["redirects"]>>>> {
  return [
    { source: "/", destination: "/login", permanent: false },
    { source: "/accounts", destination: "/settings/channels", permanent: false },
    { source: "/ai-apps", destination: "/settings/ai-apps", permanent: false },
    { source: "/studio", destination: "/app", permanent: false },
    ...localeRedirects(),
  ];
}
