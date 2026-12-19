import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/** `GET/PUT /api/accounts/{id}/slots` (and `PUT …/enabled`) — an account's weekly posting slots
 * (back/app/api/routes/connection_slots.py). Times are in the user's
 * calendar timezone (`tz`); `weekday` 0 = Monday … 6 = Sunday. */
export type PostingSlot = components["schemas"]["PostingSlot"];
export type PostingSlots = components["schemas"]["PostingSlotsResponse"];

/** `free`: also every slot in that window (instants, at most three days) a post could take now. */
export async function getAccountSlots(
  connectionId: string,
  free?: { from: string; to: string },
): Promise<PostingSlots> {
  const q = free ? `?${new URLSearchParams({ free_from: free.from, free_to: free.to })}` : "";
  return apiRequest<PostingSlots>(
    `/api/accounts/${encodeURIComponent(connectionId)}/slots${q}`,
    { method: "GET" },
  );
}

/** Turn the account's posting slots on or off; the saved slots are kept either way. */
export async function setAccountSlotsEnabled(
  connectionId: string,
  enabled: boolean,
): Promise<PostingSlots> {
  return apiRequest<PostingSlots>(
    `/api/accounts/${encodeURIComponent(connectionId)}/slots/enabled`,
    { method: "PUT", body: { enabled } },
  );
}

/** Replace the whole list; `[]` returns the account to its default slots. */
export async function updateAccountSlots(
  connectionId: string,
  slots: PostingSlot[],
): Promise<PostingSlots> {
  return apiRequest<PostingSlots>(
    `/api/accounts/${encodeURIComponent(connectionId)}/slots`,
    { method: "PUT", body: { slots } },
  );
}
