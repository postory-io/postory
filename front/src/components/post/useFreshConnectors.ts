import { useEffect, useRef, useState } from "react"
import { CONNECTORS_CHANGED_EVENT, listConnectors } from "@/services/connectors"
import { CHANNELS_OPENED_EVENT } from "@/components/post/composerChannels"
import type { ConnectorResponse } from "@/types/connector"

/**
 * The composer's accounts, read again when the user comes back from the
 * Channels tab it opened (a reconnect, a new channel), and when an account is
 * reconnected in this tab (the global X reconnect a 409 opens): the post stays
 * as it was, and the channel row shows the account as it is now. Until then,
 * and once the caller passes a new list, the caller's.
 */
export function useFreshConnectors(open: boolean, given: ConnectorResponse[]): ConnectorResponse[] {
  const [fresh, setFresh] = useState<{ source: ConnectorResponse[]; list: ConnectorResponse[] } | null>(null)
  const awayRef = useRef(false)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    const read = () => {
      listConnectors()
        .then((list) => { if (!cancelled) setFresh({ source: given, list: list.connectors }) })
        .catch(() => { /* the list the composer has stays */ })
    }
    const left = () => { awayRef.current = true }
    const back = () => {
      if (!awayRef.current || document.visibilityState !== "visible") return
      awayRef.current = false
      read()
    }
    window.addEventListener(CHANNELS_OPENED_EVENT, left)
    window.addEventListener(CONNECTORS_CHANGED_EVENT, read)
    window.addEventListener("focus", back)
    document.addEventListener("visibilitychange", back)
    return () => {
      cancelled = true
      window.removeEventListener(CHANNELS_OPENED_EVENT, left)
      window.removeEventListener(CONNECTORS_CHANGED_EVENT, read)
      window.removeEventListener("focus", back)
      document.removeEventListener("visibilitychange", back)
    }
  }, [open, given])

  return open && fresh && fresh.source === given ? fresh.list : given
}
