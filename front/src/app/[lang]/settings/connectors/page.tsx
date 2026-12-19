import { Suspense } from "react";

import { ToolConnectorsSettings } from "@/components/toolConnectors/ToolConnectorsSettings";

/** Settings → Connectors: the outside services the Postory Agent reads over MCP. */
export default function ToolConnectorsSettingsPage() {
  return <Suspense><ToolConnectorsSettings /></Suspense>;
}
