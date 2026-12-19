"use client"

import { useEffect, useRef } from "react"
import { Loader2 } from "lucide-react"
import { useRouter, useSearchParams } from "next/navigation"
import { useIntl } from "react-intl"

import { ApiError } from "@/services/api"
import { completeToolConnectorOAuth } from "@/services/toolConnectors"

import { TOOL_CONNECTORS_PATH } from "./toolConnectorText"

/** The sign-in codes that mean "start again" (a used or expired state), not a broken service. */
const RESTART_CODES = new Set(["tool_connector_oauth_state_invalid"])

/**
 * The provider's redirect: `code`, `state` and `iss`, or `error`. Posted once (a second
 * render must not spend the one-time state), then the page goes to Settings → Connectors
 * with `?status=connected|denied|reconnect|error`, which its banner says and clears.
 */
export function ToolConnectorCallback() {
  const intl = useIntl()
  const params = useSearchParams()
  const router = useRouter()
  const sent = useRef(false)

  useEffect(() => {
    if (sent.current) return
    sent.current = true
    const code = params.get("code")
    const state = params.get("state")
    const iss = params.get("iss")
    const error = params.get("error")
    const go = (status: string, name?: string) => {
      const next = new URLSearchParams({ tab: status === "connected" ? "connected" : "browse", status })
      if (name) next.set("name", name)
      router.replace(`${TOOL_CONNECTORS_PATH}?${next}`)
    }
    if (error || !code || !state) {
      go(error === "access_denied" ? "denied" : "error")
      return
    }
    completeToolConnectorOAuth({ code, state, iss })
      .then((connection) => go("connected", connection.name))
      .catch((err: unknown) => go(err instanceof ApiError && err.code && RESTART_CODES.has(err.code) ? "reconnect" : "error"))
  }, [params, router])

  return (
    <div role="status" className="flex flex-col items-center justify-center gap-3 py-24 text-sm text-muted-foreground" data-testid="tool-connector-callback">
      <Loader2 className="size-6 animate-spin" aria-hidden />
      {intl.formatMessage({ id: "tool_connectors.callback", defaultMessage: "Finishing the connection…" })}
    </div>
  )
}
