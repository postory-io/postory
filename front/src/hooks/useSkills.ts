"use client"

import { useCallback, useContext, useEffect, useRef, useState } from "react"
import { AuthContext } from "@/contexts/AuthContext"
import { isFetchNetworkError, reportClientError } from "@/lib/reportClientError"
import { createSkill, deleteSkill, listSkills, updateSkill } from "@/services/skills"
import type { CreateSkillRequest, Skill, UpdateSkillRequest } from "@/types/skill"

/** A skill was saved, changed or deleted (a chat's settings card, the gallery, Settings): every other list reads again. */
export const SKILLS_CHANGED_EVENT = "postory:skills-changed"

/** Tell every mounted skills list to read the skills again. */
export function announceSkillsChanged(): void {
  window.dispatchEvent(new Event(SKILLS_CHANGED_EVENT))
}

/** The API's cap until it answers (MAX_SKILLS_PER_USER). */
const DEFAULT_LIMIT = 50
const NO_SKILLS: Skill[] = []

/**
 * The user's skills: Settings → Skills and every composer's `/` menu and panel.
 * `enabled` off (a composer with no agent run) loads nothing. The auth context is
 * read softly: with no signed-in, verified user (the route refuses an unverified
 * one) there are no skills, never a 401 on every visit.
 */
export function useSkills({ enabled = true }: { enabled?: boolean } = {}) {
  const [skills, setSkills] = useState<Skill[]>([])
  const [limit, setLimit] = useState(DEFAULT_LIMIT)
  const [isLoading, setIsLoading] = useState(true)
  // The list has been read: until then a composer cannot tell a typed `/slug` from text.
  const [loaded, setLoaded] = useState(false)
  const mountedRef = useRef(true)
  const user = useContext(AuthContext)?.user
  const canList = enabled && user?.is_email_verified === true

  const load = useCallback(async (): Promise<unknown> => {
    try {
      // The first read seeds the defaults.
      const data = await listSkills()
      if (mountedRef.current) {
        setSkills(data.skills)
        setLimit(data.limit)
        setLoaded(true)
      }
      return null
    } catch (err) {
      reportClientError("Failed to load skills:", err)
      return err
    } finally {
      if (mountedRef.current) setIsLoading(false)
    }
  }, [])

  // The first load races navigation right after login, so a
  // network-level failure is retried once. Started from a resolved promise so no
  // state is set inside the effect body.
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

  // A chat that saved, changed or deleted a skill: the `/` menu lists it now, not after a
  // reload. Cards rendered together (a reloaded chat) make one read.
  useEffect(() => {
    if (!canList) return
    let timer: ReturnType<typeof setTimeout> | undefined
    const onChanged = () => {
      if (timer) clearTimeout(timer)
      timer = setTimeout(load, 200)
    }
    window.addEventListener(SKILLS_CHANGED_EVENT, onChanged)
    return () => {
      window.removeEventListener(SKILLS_CHANGED_EVENT, onChanged)
      if (timer) clearTimeout(timer)
    }
  }, [canList, load])

  const create = useCallback(async (data: CreateSkillRequest): Promise<Skill> => {
    const skill = await createSkill(data)
    setSkills((prev) => [...prev, skill])
    announceSkillsChanged()
    return skill
  }, [])

  const update = useCallback(async (id: string, data: UpdateSkillRequest): Promise<Skill> => {
    const updated = await updateSkill(id, data)
    setSkills((prev) => prev.map((s) => (s.id === id ? updated : s)))
    announceSkillsChanged()
    return updated
  }, [])

  const remove = useCallback(async (id: string): Promise<void> => {
    await deleteSkill(id)
    setSkills((prev) => prev.filter((s) => s.id !== id))
    announceSkillsChanged()
  }, [])

  /** Skills just sent: first in the `/` menu now, as the server records them. */
  const markUsed = useCallback((ids: string[]) => {
    if (ids.length === 0) return
    const now = new Date().toISOString()
    setSkills((prev) => prev.map((s) => (ids.includes(s.id) ? { ...s, lastUsedAt: now } : s)))
  }, [])

  // No user who may list them: none, and nothing loading.
  return {
    skills: canList ? skills : NO_SKILLS,
    limit,
    isLoading: canList && isLoading,
    loaded: canList && loaded,
    /** The read ended and nothing was read: an error, not an empty list. */
    failed: canList && !isLoading && !loaded,
    create, update, remove, markUsed,
    refresh: load,
  }
}

export type SkillsController = ReturnType<typeof useSkills>
