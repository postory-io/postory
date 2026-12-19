import { Suspense } from "react";

import { ToolConnectorCallback } from "@/components/toolConnectors/ToolConnectorCallback";

/**
 * Where a connector's sign-in comes back (the OAuth redirect URI): the page posts what the
 * provider sent to the signed-in `/api/tool-connectors/oauth/complete`, then returns to
 * Settings → Connectors with the outcome. There is no public backend callback: the app's
 * token lives in the browser, and the provider's redirect carries none.
 */
export default function ToolConnectorCallbackPage() {
  return <Suspense><ToolConnectorCallback /></Suspense>;
}
