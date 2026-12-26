import { apiRequest } from "./api"

/**
 * `GET/PUT /api/accounts/{id}/publish-prefs` — an account's finisher: a closing
 * part sent after every thread of at least `finisher_min_parts` parts
 * (back/app/api/routes/connection_publish_prefs.py). `supported` is false on a
 * network that sends no reply chain.
 */
export interface PublishPrefs {
  connection_id: string
  supported: boolean
  finisher_enabled: boolean
  finisher_text: string | null
  finisher_delay_seconds: number | null
  finisher_min_parts: number
  /** What the owner chose the last time they published there (`lastSettings.ts`). */
  last_settings?: Record<string, unknown>
}

export type PublishPrefsUpdate = Partial<Pick<
  PublishPrefs,
  "finisher_enabled" | "finisher_text" | "finisher_delay_seconds" | "finisher_min_parts"
>>

export async function getPublishPrefs(connectionId: string): Promise<PublishPrefs> {
  return apiRequest<PublishPrefs>(
    `/api/accounts/${encodeURIComponent(connectionId)}/publish-prefs`,
    { method: "GET" },
  )
}

/** Change the supplied fields; the text is checked against the account's own limit. */
export async function updatePublishPrefs(
  connectionId: string,
  update: PublishPrefsUpdate,
): Promise<PublishPrefs> {
  return apiRequest<PublishPrefs>(
    `/api/accounts/${encodeURIComponent(connectionId)}/publish-prefs`,
    { method: "PUT", body: update },
  )
}
