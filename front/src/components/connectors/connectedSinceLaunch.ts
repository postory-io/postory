import { listConnectors } from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Server vs browser clock slack when matching a connection to the launch. */
const CONNECTED_SKEW_MS = 2_000;

/** Past this the connection read counts as failed: the caller reports its stall. */
const CONNECTED_READ_TIMEOUT_MS = 3_000;

/** Whether this connection was made since the launch: not an older one. */
export function madeSinceLaunch(connection: ConnectorResponse, startedAt: number): boolean {
  return Date.parse(connection.connected_at) >= startedAt - CONNECTED_SKEW_MS;
}

/**
 * The connection of this platform made since the launch (not an older one), if
 * any: the connect finished in another tab or document while this one slept, so
 * its wake is no stall. A failed or slow read finds none.
 */
export async function connectedSinceLaunch(
  platform: string,
  startedAt: number,
): Promise<ConnectorResponse | undefined> {
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    const { connectors } = await Promise.race([
      listConnectors(),
      new Promise<never>((_, reject) => {
        timeout = setTimeout(() => reject(new Error("timeout")), CONNECTED_READ_TIMEOUT_MS);
      }),
    ]);
    return connectors.find((c) => c.platform === platform && madeSinceLaunch(c, startedAt));
  } catch {
    return undefined;
  } finally {
    clearTimeout(timeout);
  }
}
