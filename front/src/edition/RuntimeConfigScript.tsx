import { connection } from "next/server";

import { BootScript } from "@/components/BootScript";
import { RUNTIME_CONFIG } from "@/edition/runtimeConfig";

/**
 * The installation's own values, written into every page before any other script reads them. It makes every page
 * render when it is asked for, never once at build time: a page built ahead would carry the build's values, not this
 * server's.
 */
export async function RuntimeConfigScript() {
  await connection();
  const json = JSON.stringify(RUNTIME_CONFIG).replace(/</g, "\\u003c");
  return <BootScript code={`window.__POSTORY_CONFIG__=${json};`} />;
}
