import type { NextConfig } from "next";

type Images = NonNullable<NextConfig["images"]>;
export type ImageHost = Exclude<NonNullable<Images["remotePatterns"]>[number], URL>;
export type ProxyRewrite = { source: string; destination: string };

/**
 * An image is built with neither address (they are read when the server starts: runtimeConfig.ts), so it serves
 * the bundled store at its default path; `next dev` has both and follows them.
 */
const SITE = process.env.SITE_URL;
const MEDIA_ADDRESS = process.env.MEDIA_URL;
const MEDIA = new URL(MEDIA_ADDRESS || "http://none");
const IS_BUNDLED = !SITE || !MEDIA_ADDRESS || MEDIA.origin === new URL(SITE).origin;
const MEDIA_PATH = !IS_BUNDLED ? "" : MEDIA_ADDRESS ? MEDIA.pathname.replace(/\/$/, "") : "/postory-media";

/**
 * The bundled file store under the app's own origin. The proxy in front serves it to people; this one is for the
 * page server itself, which reads a picture by its public address before it resizes it, and on one computer that
 * address (http://localhost:3000/…) is its own.
 */
export const PROXY_REWRITES: ProxyRewrite[] = MEDIA_PATH
  ? [{ source: `${MEDIA_PATH}/:path*`, destination: `http://files:7070${MEDIA_PATH}/:path*` }]
  : [];

/** The dev tunnel used when NGROK_DOMAIN is not set. */
export const DEV_TUNNEL_HOST = "";

/**
 * Where this installation's own media and avatars are served from: the same address the
 * back end writes into every media URL (R2_PUBLIC_URL), as MEDIA_URL. An image has none at build time: its
 * start script adds the one its server is given (copy front/runtime-images.cjs).
 */
function ownMedia(address: string | undefined): ImageHost[] {
  if (!address) return [];
  const url = new URL(address);
  return [{
    protocol: url.protocol === "http:" ? "http" : "https",
    hostname: url.hostname,
    port: url.port,
    pathname: `${url.pathname.replace(/\/$/, "")}/**`,
  }];
}

export const IMAGE_HOSTS: ImageHost[] = ownMedia(MEDIA_ADDRESS);

/**
 * The last word of an edition on the config. An own server's files may stand at an inside address (its domain leads
 * back to it), which the picture resizer refuses by default; it still reads the listed hosts alone, and follows none
 * of them elsewhere: a redirect is not checked against the list.
 */
export const withEdition = (nextConfig: NextConfig): NextConfig => ({
  ...nextConfig,
  images: { ...nextConfig.images, dangerouslyAllowLocalIP: true, maximumRedirects: 0 },
});
