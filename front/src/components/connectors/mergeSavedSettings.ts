import type { AccountSettingsResponse, AccountSettingsUpdate } from "@/types/connector";

/** Fields the server sets with a sent one: who set the posting language, when, and its read. */
const COMPANIONS: Partial<Record<keyof AccountSettingsUpdate, (keyof AccountSettingsResponse)[]>> = {
  posting_language: ["posting_language_source", "posting_language_at", "posting_language_reading"],
};

/**
 * The account settings after a save lands: only the fields that save sent, and
 * only where the form still holds what was sent. A field typed into while the
 * request was out keeps the newer text (an autosave lands while the user types
 * in the next box), and the fields the save did not send keep what the page
 * loaded (a "Refresh writing profile" may be writing the profile meanwhile).
 */
export function mergeSavedSettings(
  current: AccountSettingsResponse,
  sent: AccountSettingsUpdate,
  saved: AccountSettingsResponse,
): AccountSettingsResponse {
  const next = { ...current };
  for (const key of Object.keys(sent) as (keyof AccountSettingsUpdate)[]) {
    if (current[key] === sent[key]) {
      (next as Record<string, unknown>)[key] = saved[key];
      for (const companion of COMPANIONS[key] ?? []) {
        (next as Record<string, unknown>)[companion] = saved[companion];
      }
    }
  }
  return next;
}
