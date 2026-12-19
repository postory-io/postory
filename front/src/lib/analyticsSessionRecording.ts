import type { UserResponse } from "@/types/auth";

/** No product analytics here: no recorder to set for the account that signed in. */
export function applyRecordingPolicy(user: Pick<UserResponse, "is_admin">): void {
  void user;
}

/** What product analytics knows of the person past their email and name: nothing. */
export function analyticsPerson(user: Pick<UserResponse, "is_admin">): Record<string, unknown> {
  void user;
  return {};
}
