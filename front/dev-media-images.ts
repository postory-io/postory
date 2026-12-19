import type { NextConfig } from "next";

type ImagesConfig = NonNullable<NextConfig["images"]>;
type RemotePattern = Exclude<NonNullable<ImagesConfig["remotePatterns"]>[number], URL>;

/**
 * Dev only: dev media lives on the local MinIO
 * (docker-compose.yml `media-s3`), so post media and avatars uploaded on dev
 * carry `http://minio.dev.localhost:9100/postory-media/...` URLs. Without this
 * /_next/image answers 400 for them and the preview shows its ImageOff
 * fallback. Inside the compose network the alias resolves to the MinIO
 * container's private IP, which Next's optimizer refuses unless
 * `dangerouslyAllowLocalIP` is on — so that is on for dev too.
 *
 * Production (`next build` / `next start`, NODE_ENV=production) gets nothing
 * from here: its image config stays exactly the https list in next.config.ts.
 */
export function devMediaImages(nodeEnv: string | undefined): {
  remotePatterns: RemotePattern[];
  dangerouslyAllowLocalIP?: true;
} {
  if (nodeEnv === "production") return { remotePatterns: [] };
  return {
    remotePatterns: [
      { protocol: "http", hostname: "minio.dev.localhost", port: "9100", pathname: "/postory-media/**" },
    ],
    dangerouslyAllowLocalIP: true,
  };
}
