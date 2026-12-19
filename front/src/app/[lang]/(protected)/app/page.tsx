import { Suspense } from "react";

import { homeMedia } from "@/components/landing/home/homeMedia";
import { bandMedia } from "@/components/start/band/bandMedia";
import { StartPage } from "@/components/start/StartPage";

/**
 * `/app` — the agent's start page (`components/start`). A server component
 * only to read the landing loops the band shows (`homeMedia`: fs, each URL with
 * its `?v=` content version) and hand them to the client page. Inside a
 * Suspense boundary: its arrival reads `?from=` / `?prompt=` with
 * `useSearchParams`, which Next requires one around for a prerender.
 * `?example=<id>` ("Try this prompt" from the site) puts that example in the composer
 * (`useExampleArrival`).
 */
export default function AppStartPage() {
  const media = bandMedia((name) => homeMedia(name));
  return (
    <Suspense fallback={null}>
      <StartPage media={media} />
    </Suspense>
  );
}
