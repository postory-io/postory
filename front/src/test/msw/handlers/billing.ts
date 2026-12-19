/**
 * The usage snapshot: the one billing read the open edition makes, the gate probe every
 * protected page fires. The cloud's plans, credits and payments answer from its own half
 * of this file.
 */
import { http, HttpResponse } from "msw";

import { api } from "../base";
import { usageFixture, type UsageSnapshot } from "../../factories/usage";

export function usageHandlers(usage: UsageSnapshot = usageFixture()) {
  return [
    http.get(api("/api/usage/me"), () => HttpResponse.json(usage)),
    http.get(api("/api/usage"), () => HttpResponse.json(usage)),
  ];
}

export const defaultBillingHandlers = usageHandlers();

/** The cloud's credit balance and plan state, for a test that sets them; the open edition reads neither, so here
 * there is nothing to answer. */
export function balanceHandlers(_: { credits?: object; subscription?: object } = {}) {
  return [];
}
