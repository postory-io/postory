import { reportFetchNetworkFailure } from "@/services/apiRetry";

/**
 * One JSON of `locales/`, read as a file and never compiled: the server reads it from disk (next.config.ts
 * `outputFileTracingIncludes` puts it into the runtime image), a browser fetches the static file `url` names.
 *
 * As modules (`import()`) the languages' files were compiled for the browser and the server, with source maps,
 * and held ~0.5 GiB of the prod front build's memory. The edge keeps the fetched files across a
 * deploy, like the chunks, by a Cloudflare rule named
 *
 * @param file its path under `src/locales/`
 * @param url  `new URL("<that file>", import.meta.url)`, the path a plain string: the bundler reads it
 */
export async function readLocaleFile<T>(file: string, url: () => URL): Promise<T> {
  if (typeof window === "undefined") {
    const [{ readFile }, { join }] = await Promise.all([import("node:fs/promises"), import("node:path")]);
    return JSON.parse(await readFile(join(process.cwd(), "src/locales", file), "utf8")) as T;
  }
  const startedAt = performance.now();
  const { pathname } = url();
  try {
    const response = await fetch(pathname);
    if (!response.ok) throw new Error(`GET ${pathname}: ${response.status}`);
    return (await response.json()) as T;
  } catch (error) {
    // A lost connection, or a load the browser cut on leaving the page (which is not reported at all).
    if (error instanceof TypeError) reportFetchNetworkFailure(pathname, "GET", error, startedAt);
    throw error;
  }
}
