"use client"

import { useCallback, useEffect, useMemo, useState } from "react"

import { getLibraryFolderCounts, listLibraryFolders, type MediaFolder, type MediaFolderCounts } from "@/services/mediaLibrary"

export interface FolderEntry {
  folder: MediaFolder
  depth: number
}

function orderFolders(folders: MediaFolder[]): FolderEntry[] {
  const children = new Map<string | null, MediaFolder[]>()
  for (const folder of [...folders].sort((a, b) => a.name.localeCompare(b.name))) {
    const siblings = children.get(folder.parent_id) ?? []
    siblings.push(folder)
    children.set(folder.parent_id, siblings)
  }

  const entries: FolderEntry[] = []
  const pending = (children.get(null) ?? []).reverse().map((folder) => ({ folder, depth: 0 }))
  for (let entry = pending.pop(); entry; entry = pending.pop()) {
    entries.push(entry)
    const nested = children.get(entry.folder.id) ?? []
    for (let index = nested.length - 1; index >= 0; index -= 1) {
      pending.push({ folder: nested[index], depth: entry.depth + 1 })
    }
  }
  return entries
}

/** A folder's id and the ids of every folder inside it. */
export function folderTree(entries: FolderEntry[], folderId: string): Set<string> {
  const tree = new Set([folderId])
  // Entries come parent before child, so one pass collects every level.
  for (const { folder } of entries) {
    if (folder.parent_id && tree.has(folder.parent_id)) tree.add(folder.id)
  }
  return tree
}

export function useLibraryFolders(active: boolean) {
  const [folders, setFolders] = useState<MediaFolder[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const entries = useMemo(() => orderFolders(folders ?? []), [folders])

  useEffect(() => {
    if (!active) return
    let current = true
    void listLibraryFolders().then(
      (next) => {
        if (!current) return
        setFolders(next)
        setError(null)
      },
      (err: unknown) => {
        if (!current) return
        console.error("Media folders failed to load", err)
        setError(err)
      },
    )
    return () => { current = false }
  }, [active, reloadKey])

  return {
    entries,
    ready: folders !== null,
    error,
    reload: () => setReloadKey((key) => key + 1),
    addLocal: (folder: MediaFolder) => setFolders((prev) => [...(prev ?? []).filter((entry) => entry.id !== folder.id), folder]),
    /** Drop folders the server deleted (a folder and everything inside it). */
    removeLocal: (ids: Set<string>) => setFolders((prev) => (prev ?? []).filter((entry) => !ids.has(entry.id))),
  }
}

/**
 * How many files General and each folder show when opened, in one request.
 * `reload` after anything that adds, moves or removes files; null until loaded
 * (or when it failed: the rows then show no number).
 */
export function useLibraryFolderCounts(active: boolean) {
  const [counts, setCounts] = useState<MediaFolderCounts | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    if (!active) return
    let current = true
    void getLibraryFolderCounts().then(
      (next) => { if (current) setCounts(next) },
      (err: unknown) => { if (current) console.error("Media folder counts failed to load", err) },
    )
    // A later reload supersedes this one: a slower earlier answer never overwrites it.
    return () => { current = false }
  }, [active, reloadKey])

  return { counts, reload: useCallback(() => setReloadKey((key) => key + 1), []) }
}
