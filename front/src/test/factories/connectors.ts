/**
 * Social connection factories.
 *
 * Platform is the axis this whole product varies on, so every state that
 * changes a rendering decision gets a named preset — a test that says
 * `suspendedConnector()` reads better and breaks louder than one that spells
 * out `{ suspended: true }` inline.
 *
 * Platform facts baked in: X / Threads / LinkedIn are co-equal main platforms;
 * LinkedIn is currently paused behind a flag, so `linkedInConnector()` exists
 * for the "not connectable / not multi-publishable" cases only.
 */
import type { ConnectorResponse } from "@/types/connector";

import { backendIso, AT_DATE } from "../support/time";
import { uid, uuid } from "../support/ids";

export function makeConnector(overrides: Partial<ConnectorResponse> = {}): ConnectorResponse {
  const platform = overrides.platform ?? "x";
  const handle = overrides.platform_username ?? `tester_${uid()}`;
  return {
    id: uuid(),
    platform,
    platform_user_id: `pid-${uid()}`,
    platform_username: handle,
    platform_display_name: "Test Account",
    platform_avatar_url: null,
    verified_type: null,
    bio: "Testing in production, responsibly.",
    processing_status: "completed",
    processing_error: null,
    processing_stage: null,
    posts_fetched_count: 120,
    replies_fetched_count: 40,
    connected_at: backendIso(AT_DATE),
    token_status: "valid",
    requires_reauth: false,
    reply_permission: platform === "threads" ? true : null,
    is_plan_paused: false,
    suspended: false,
    new_posts_trained: 0,
    ...overrides,
  };
}

/** §32 spells it `connectorFixture`, §29 `connector`. Same builder. */
export const connectorFixture = makeConnector;
export const connector = makeConnector;

export const makeXConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "x", ...o });

export const makeThreadsConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "threads", reply_permission: true, ...o });

export const makeBlueskyConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "bluesky", ...o });

/** LinkedIn is paused — use for "cannot connect / cannot multi-publish" cases. */
export const makeLinkedInConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "linkedin", reply_permission: null, ...o });

export const threadsConnector = makeThreadsConnector;
export const blueskyConnector = makeBlueskyConnector;
export const linkedInConnector = makeLinkedInConnector;

/* ------------------------------------------------------------------ *
 * State presets — every one of these changes what the card renders.
 * ------------------------------------------------------------------ */

/** Over the plan's `max_social_accounts` cap: visible, badged, unusable. */
export const suspendedConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ suspended: true, ...o });

/** Token expired — publish/refresh must be blocked and a reconnect offered. */
export const expiredConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ token_status: "expired", ...o });

export const refreshFailedConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ token_status: "refresh_failed", ...o });

/** X still on OAuth 1.0a — every action must 409 into the reconnect modal. */
export const reauthConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "x", requires_reauth: true, ...o });

/** Billing paused because the account was blocked. */
export const pausedConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ is_plan_paused: true, ...o });

export const processingConnector = (
  stage: NonNullable<ConnectorResponse["processing_stage"]> = "fetching_posts",
  platform: string = "x",
  o: Partial<ConnectorResponse> = {},
) =>
  makeConnector({
    platform,
    processing_status: "processing",
    processing_stage: stage,
    posts_fetched_count: null,
    ...o,
  });

export const erroredConnector = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({
    processing_status: "error",
    processing_error: "Rate limited by the provider",
    ...o,
  });

/** Threads connected before the reply scopes were approved — cannot thread. */
export const threadsNoReplyPermission = (o: Partial<ConnectorResponse> = {}) =>
  makeConnector({ platform: "threads", reply_permission: false, ...o });



export const verifiedConnector = (
  verifiedType: "blue" | "business" | "threads" = "blue",
  o: Partial<ConnectorResponse> = {},
) => makeConnector({ verified_type: verifiedType, ...o });
