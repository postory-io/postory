import { useIntl } from "react-intl"
import { useNetworks } from "@/contexts/NetworksContext"
import { capabilityGate, type CapabilityGate } from "@/lib/capabilities"
import type { ConnectorResponse } from "@/types/connector"

/**
 * `name` (a registry capability: `first_comment`, `thread`, `delete`…) across
 * the selected accounts — `{allowed, partial, reason, affected}` in the user's
 * language, re-read when the network catalog arrives (`lib/capabilities`).
 */
export function useCapability(connections: readonly ConnectorResponse[], name: string): CapabilityGate<ConnectorResponse> {
  const { locale } = useIntl()
  useNetworks()
  return capabilityGate(connections, name, locale)
}
