import { createContext, useContext } from "react"

/**
 * Alt text is saved on the attachment the moment the user saves it (a PATCH),
 * outside the post's own Save. In an opened post the composer keeps each
 * attachment's alt as it was before its first change here, so Discard puts it
 * back (`useComposerArchive`); Save keeps the new one.
 */
export interface ComposerAltLedger {
  /** An attachment's alt changed on `postId`: `previous` is the alt it had before this save. */
  record: (postId: string, mediaId: string, previous: string | null) => void
}

export const ComposerAltLedgerContext = createContext<ComposerAltLedger | null>(null)

/** The composer's ledger, or null outside a composer (nothing to put back). */
export function useComposerAltLedger(): ComposerAltLedger | null {
  return useContext(ComposerAltLedgerContext)
}
