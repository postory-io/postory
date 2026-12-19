export type PostCopyTarget = "shared" | string

/**
 * Ids that carry a stored version, however it is stored: a plain
 * `contentOverrides` map, a `partsOverrides` map (a per-account THREAD version
 * lives only there), or a ready-made set of the union.
 */
export type VersionedTargets =
  | Readonly<Record<string, unknown>>
  | ReadonlySet<string>

function hasVersion(targets: VersionedTargets, connectionId: string): boolean {
  if (targets instanceof Set) return (targets as ReadonlySet<string>).has(connectionId)
  return (targets as Record<string, unknown> | undefined)?.[connectionId] !== undefined
}

/**
 * Keep the editor pointed at the copy that the current delivery plan will use.
 *
 * With one account an existing account override opens as the editor's value
 * (its tab), and "All channels" pins the shared text instead. Keeping the
 * override internal (instead of promoting it into the canonical post) makes
 * account selection reversible: adding another account later still inherits
 * the real Original copy.
 *
 * Pass EVERY id that has a version, not just the text ones: a thread version is
 * written to `partsOverrides` alone, so a content-only view of the world sees no
 * version for the single destination, snaps the editor back to "shared", and the
 * notice's "Show @handle's version" button does nothing.
 */
export function reconcileActiveCopyTarget(
  selectedConnectionIds: ReadonlySet<string>,
  versionedTargets: VersionedTargets,
  activeTarget: PostCopyTarget,
  /**
   * The user asked, from the single-target notice, to edit the Original. Without
   * this the pull below drags the editor straight back to the account version on
   * the very next render, so "Edit original" would be a no-op.
   */
  sharedPinned = false,
): PostCopyTarget {
  if (selectedConnectionIds.size === 1) {
    const onlyConnectionId = selectedConnectionIds.values().next().value
    // The one channel's tab: its own version, or the shared text it inherits
    // until "Edit only for" (the user may stay on it before making one).
    if (
      !sharedPinned &&
      onlyConnectionId &&
      (hasVersion(versionedTargets, onlyConnectionId) || activeTarget === onlyConnectionId)
    ) {
      return onlyConnectionId
    }
    return "shared"
  }

  if (activeTarget !== "shared" && !selectedConnectionIds.has(activeTarget)) {
    return "shared"
  }

  return activeTarget
}
