"use client"

import { useCallback, useContext, useEffect, useRef, useState } from "react"
import { AuthContext } from "@/contexts/AuthContext"
import { reportClientError } from "@/lib/reportClientError"
import {
  approveToolConnectorSnapshot,
  disconnectToolConnection,
  listToolConnections,
  updateToolConnection,
  type ToolConnection,
  type ToolConnectorPolicy,
} from "@/services/toolConnectors"

/** The server's cap until it answers (`service.MAX_CONNECTIONS`). */
const DEFAULT_LIMIT = 10

/**
 * The user's tool connections (Settings → Connectors, the composer's Connectors tab). As
 * `useElements`: `enabled` off loads nothing, and with no signed-in, verified user there
 * is nothing to list. Every change answers the connection as it now is; it replaces the
 * row in place.
 */
export function useToolConnections({ enabled = true }: { enabled?: boolean } = {}) {
  const [connections, setConnections] = useState<ToolConnection[]>([])
  const [limit, setLimit] = useState(DEFAULT_LIMIT)
  const [isLoading, setIsLoading] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  const mountedRef = useRef(true)
  const user = useContext(AuthContext)?.user
  const canList = enabled && user?.is_email_verified === true

  const refresh = useCallback(async () => {
    try {
      const data = await listToolConnections()
      if (!mountedRef.current) return
      setConnections(data.connections)
      setLimit(data.limit)
      setLoaded(true)
      setFailed(false)
    } catch (err) {
      reportClientError("Failed to load tool connections:", err)
      if (mountedRef.current) setFailed(true)
    } finally {
      if (mountedRef.current) setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!canList) return
    mountedRef.current = true
    void Promise.resolve().then(refresh)
    return () => { mountedRef.current = false }
  }, [canList, refresh])

  const put = useCallback((row: ToolConnection) => {
    setConnections((rows) => rows.some((r) => r.id === row.id) ? rows.map((r) => (r.id === row.id ? row : r)) : [...rows, row])
  }, [])

  const setEnabled = useCallback(async (id: string, on: boolean) => put(await updateToolConnection(id, { enabled: on })), [put])
  const setPolicy = useCallback(
    async (id: string, tool: string, policy: ToolConnectorPolicy) => put(await updateToolConnection(id, { policies: { [tool]: policy } })),
    [put],
  )
  const approveReview = useCallback(async (id: string) => put(await approveToolConnectorSnapshot(id)), [put])
  const disconnect = useCallback(async (id: string) => {
    await disconnectToolConnection(id)
    setConnections((rows) => rows.filter((r) => r.id !== id))
  }, [])

  return { connections, limit, isLoading: canList && isLoading, loaded, failed, refresh, put, setEnabled, setPolicy, approveReview, disconnect }
}
