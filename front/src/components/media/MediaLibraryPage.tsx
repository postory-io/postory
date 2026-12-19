"use client"

import { useCallback, useState } from "react"

import { MediaLibraryDialog } from "./MediaLibraryDialog"
import { useMediaCreate } from "./useMediaCreate"

/**
 * The Media page: the library inline with its Create actions. The composer
 * they open is mounted here, not in the library dialog, which the composer
 * itself opens as its From library picker.
 */
export function MediaLibraryPage() {
  // A post made from here: each tile's "in N posts" is read again.
  const [refresh, setRefresh] = useState(0)
  const { createPostModal, ...create } = useMediaCreate(useCallback(() => setRefresh((n) => n + 1), []))
  return (
    <>
      <MediaLibraryDialog open inline create={create} refresh={refresh} />
      {createPostModal}
    </>
  )
}
