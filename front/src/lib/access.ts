/**
 * What the signed-in account may do, as the server says it (`access_state`).
 *
 * `lapsed` is view mode: no trial, no plan, no credits. Everything opens
 * and drafts save; every other act asks for the trial or a plan first. Mirrors
 * `back/app/services/access.py`, which decides and refuses; this only decides what shows.
 */

export type AccessState = "active" | "trialing" | "lapsed";

const ACCESS_STATES: ReadonlySet<string> = new Set<AccessState>(["active", "trialing", "lapsed"]);

/** What the auth user, the plan (`SubscriptionInfo`) and the usage all carry. */
export interface AccessUserLike {
  access_state?: AccessState | string | null;
}

/**
 * Never inferred: a client that guessed `lapsed` from a missing field would stop a paying
 * user. A wrong "active" costs one request the server refuses with its reason.
 */
export function accessState(user: AccessUserLike | null | undefined): AccessState {
  const declared = user?.access_state;
  return typeof declared === "string" && ACCESS_STATES.has(declared) ? (declared as AccessState) : "active";
}

/** View mode: look around and write drafts. */
export function isReadOnly(user: AccessUserLike | null | undefined): boolean {
  return accessState(user) === "lapsed";
}
