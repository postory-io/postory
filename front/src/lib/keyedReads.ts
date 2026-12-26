"use client"

import { useEffect, useSyncExternalStore } from "react"

export interface KeyedRead<T> {
  /** The last answer; it stays while a newer one is read. */
  value?: T
  /** The last read failed; the next answer clears it. */
  error?: unknown
}

/**
 * One read per id for the whole page, shared by every component that shows it
 * (an account's last choices, what a TikTok account allows). An id not in the
 * record is still being read.
 */
export function keyedReads<T>(read: (id: string) => Promise<T>, freshMs = 60_000) {
  let snapshot: Readonly<Record<string, KeyedRead<T>>> = {}
  const listeners = new Set<() => void>()
  const latest = new Map<string, { at: number }>()

  const load = (id: string) => {
    const run = { at: Date.now() }
    latest.set(id, run)
    const settle = (next: KeyedRead<T>) => {
      if (latest.get(id) !== run) return // a newer read answers
      snapshot = { ...snapshot, [id]: next }
      listeners.forEach((listener) => listener())
    }
    read(id).then(
      (value) => settle({ value }),
      (error: unknown) => settle({ value: snapshot[id]?.value, error }),
    )
  }
  const subscribe = (listener: () => void) => {
    listeners.add(listener)
    return () => { listeners.delete(listener) }
  }
  const current = () => snapshot

  return {
    /** Read again the ids some component has asked for (what they hold just changed); one that only failed is being read anew. */
    refresh(ids: Iterable<string>) {
      for (const id of ids) {
        if (!latest.has(id)) continue
        if (snapshot[id]?.error !== undefined && snapshot[id].value === undefined) {
          snapshot = Object.fromEntries(Object.entries(snapshot).filter(([key]) => key !== id))
          listeners.forEach((listener) => listener())
        }
        load(id)
      }
    },
    /** The reads by id; those of `ids` older than `freshMs` are read again. */
    useReads(ids: readonly string[]): Readonly<Record<string, KeyedRead<T>>> {
      const reads = useSyncExternalStore(subscribe, current, current)
      const key = ids.join(",")
      useEffect(() => {
        for (const id of key ? key.split(",") : []) {
          if (Date.now() - (latest.get(id)?.at ?? -Infinity) >= freshMs) load(id)
        }
      }, [key])
      return reads
    },
  }
}
