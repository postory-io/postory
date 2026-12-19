"use client"

import { useCallback, useContext, useEffect, useRef, useState } from "react"
import { AuthContext } from "@/contexts/AuthContext"
import { isFetchNetworkError, reportClientError } from "@/lib/reportClientError"
import { createElement, deleteElement, listElements, updateElement, type UpdatedElement } from "@/services/elements"
import type { ElementDraft, Element, UpdateElementRequest } from "@/types/elements"

/** The elements were changed (a chat's settings card, a save from a chat file, Settings): every other list reads again. */
export const ELEMENTS_CHANGED_EVENT = "postory:elements-changed"

/** Tell every mounted elements list to read the items again. */
export function announceElementsChanged(): void {
  window.dispatchEvent(new Event(ELEMENTS_CHANGED_EVENT))
}

/** The API's cap until it answers. */
const DEFAULT_LIMIT = 100
const NO_ITEMS: Element[] = []

/**
 * The user's elements: Settings → Elements and every composer's `@` menu and panel. As
 * `useSkills`: `enabled` off loads nothing, and the auth context is read softly, so with
 * no signed-in, verified user there are no items, never a 401 on every visit.
 */
export function useElements({ enabled = true }: { enabled?: boolean } = {}) {
  const [items, setItems] = useState<Element[]>([])
  const [limit, setLimit] = useState(DEFAULT_LIMIT)
  const [isLoading, setIsLoading] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)
  const mountedRef = useRef(true)
  const user = useContext(AuthContext)?.user
  const canList = enabled && user?.is_email_verified === true

  const load = useCallback(async (): Promise<unknown> => {
    try {
      const data = await listElements()
      if (mountedRef.current) {
        setItems(data.items)
        setLimit(data.limit)
        setLoaded(true)
        setFailed(false)
      }
      return null
    } catch (err) {
      reportClientError("Failed to load the elements:", err)
      if (mountedRef.current) setFailed(true)
      return err
    } finally {
      if (mountedRef.current) setIsLoading(false)
    }
  }, [])

  // As useSkills: the first load races navigation right after login, so a network-level
  // failure is retried once. Started from a resolved promise so no state is set inside
  // the effect body.
  useEffect(() => {
    if (!canList) return
    mountedRef.current = true
    let retryTimer: ReturnType<typeof setTimeout> | undefined
    Promise.resolve()
      .then(load)
      .then((err) => {
        if (!err || !isFetchNetworkError(err) || !mountedRef.current) return
        retryTimer = setTimeout(load, 1500)
      })
    return () => {
      mountedRef.current = false
      if (retryTimer) clearTimeout(retryTimer)
    }
  }, [canList, load])

  // Changed in a chat: the `@` menu lists it now, not after a reload.
  useEffect(() => {
    if (!canList) return
    let timer: ReturnType<typeof setTimeout> | undefined
    const onChanged = () => {
      if (timer) clearTimeout(timer)
      timer = setTimeout(load, 200)
    }
    window.addEventListener(ELEMENTS_CHANGED_EVENT, onChanged)
    return () => {
      window.removeEventListener(ELEMENTS_CHANGED_EVENT, onChanged)
      if (timer) clearTimeout(timer)
    }
  }, [canList, load])

  const create = useCallback(async (data: ElementDraft): Promise<Element> => {
    const item = await createElement(data)
    setItems((prev) => [...prev, item])
    announceElementsChanged()
    return item
  }, [])

  const update = useCallback(async (id: string, data: UpdateElementRequest): Promise<UpdatedElement> => {
    const updated = await updateElement(id, data)
    const item: Element & { skillsRewritten?: number } = { ...updated }
    delete item.skillsRewritten
    setItems((prev) => prev.map((one) => (one.id === id ? item : one)))
    announceElementsChanged()
    return updated
  }, [])

  const remove = useCallback(async (id: string): Promise<void> => {
    await deleteElement(id)
    setItems((prev) => prev.filter((item) => item.id !== id))
    announceElementsChanged()
  }, [])

  /** Items just sent: first in the `@` menu now, as the server records them. */
  const markUsed = useCallback((ids: string[]) => {
    if (ids.length === 0) return
    const now = new Date().toISOString()
    setItems((prev) => prev.map((item) => (ids.includes(item.id) ? { ...item, lastUsedAt: now } : item)))
  }, [])

  const refresh = useCallback(async (): Promise<void> => {
    setIsLoading(true)
    await load()
  }, [load])

  // No user who may list them: none, and nothing loading.
  return {
    items: canList ? items : NO_ITEMS,
    limit,
    isLoading: canList && isLoading,
    loaded: canList && loaded,
    /** The list was never read (no answer, or a refusal): nothing to show, not an empty kit. */
    failed: canList && failed && !loaded,
    create, update, remove, markUsed, refresh,
  }
}
