"use client"

import { useCallback, useEffect, useState } from "react"

import { reportClientError } from "@/lib/reportClientError"
import { getToolConnection, type ToolConnectionDetail } from "@/services/toolConnectors"

/**
 * One connection's detail (its tools' schemas and annotations, its review's changes), read when a
 * view needs it — the review dialog, an expanded tool list — never for the whole list. `version`
 * (the connection's `updated_at`) moving reads it again: a PATCH or an approve answers only the light view.
 */
export function useToolConnectionDetail(id: string | null, version?: string) {
  const [detail, setDetail] = useState<ToolConnectionDetail | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!id) return
    let live = true
    Promise.resolve()
      .then(() => {
        if (live) setFailed(false)
        return getToolConnection(id)
      })
      .then((row) => { if (live) setDetail(row) })
      .catch((err: unknown) => {
        reportClientError("Failed to load the tool connection:", err)
        if (live) setFailed(true)
      })
    return () => { live = false }
  }, [id, version, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  const current = detail && detail.id === id ? detail : null
  return { detail: current, failed: failed && !current, loading: !!id && !current && !failed, retry }
}
