/**
 * Auth, connectors, reference data, notifications, onboarding.
 *
 * Every handler pack is a FUNCTION taking the state it should serve, so a test
 * declares the world in one line:
 *
 *   server.use(...authHandlers({ user: makeAdminUser() }));
 */
import { http, HttpResponse } from "msw";

import type { CloudLink } from "@/services/cloudLink";
import type { ConnectorResponse } from "@/types/connector";
import type { UserResponse } from "@/types/auth";
import type { AllReferences } from "@/types/reference";
import type { Notification } from "@/types/notification";
import type { OnboardingStatusResponse } from "@/types/onboarding";

import { api } from "../base";
import { makeUser } from "../../factories/user";
import { makeReferenceData } from "../../factories/reference";
import {
  onboardingStatusFixture,
  paginatedNotifications,
} from "../../factories/misc";

export interface AuthHandlerOptions {
  user?: UserResponse | null;
  /** Fail `GET /api/auth/me` this many times before succeeding — the retry path. */
  failTimes?: number;
  /** Status used for those failures. 401 clears the token; 502 is retried. */
  failStatus?: number;
}

export function authHandlers({
  user = makeUser(),
  failTimes = 0,
  failStatus = 401,
}: AuthHandlerOptions = {}) {
  let remainingFailures = failTimes;
  return [
    http.get(api("/api/auth/me"), () => {
      if (remainingFailures > 0) {
        remainingFailures--;
        return HttpResponse.json({ detail: "Not authenticated" }, { status: failStatus });
      }
      if (!user) return HttpResponse.json({ detail: "Not authenticated" }, { status: 401 });
      return HttpResponse.json(user);
    }),
    http.post(api("/api/auth/login"), () =>
      HttpResponse.json({ access_token: "test-token", token_type: "bearer" }),
    ),
    http.post(api("/api/auth/register"), () =>
      HttpResponse.json({ access_token: "test-token", token_type: "bearer", is_new_user: true }),
    ),
    http.post(api("/api/auth/google"), () =>
      HttpResponse.json({ access_token: "test-token", token_type: "bearer" }),
    ),
    http.post(api("/api/auth/forgot-password"), () => HttpResponse.json({ message: "sent" })),
    http.post(api("/api/auth/reset-password"), () => HttpResponse.json({ message: "ok" })),
    http.get(api("/api/auth/registration-status"), () => HttpResponse.json({ open: true })),
    http.put(api("/api/auth/profile"), async ({ request }) => {
      const body = (await request.json()) as Partial<UserResponse>;
      return HttpResponse.json({ ...(user ?? makeUser()), ...body });
    }),
  ];
}

export function connectorHandlers(connectors: ConnectorResponse[] = []) {
  return [
    http.get(api("/api/accounts"), () => HttpResponse.json({ connectors })),
    http.get(api("/api/accounts/:id"), ({ params }) => {
      const found = connectors.find((c) => c.id === params.id);
      return found
        ? HttpResponse.json(found)
        : HttpResponse.json({ detail: "Not found" }, { status: 404 });
    }),
    http.delete(api("/api/accounts/:id"), () => new HttpResponse(null, { status: 204 })),
    http.get(api("/api/accounts/x/auth-url"), () =>
      HttpResponse.json({ auth_url: "https://x.com/i/oauth2/authorize", state: "s" }),
    ),
    http.get(api("/api/accounts/threads/auth-url"), () =>
      HttpResponse.json({ auth_url: "https://threads.net/oauth/authorize" }),
    ),
  ];
}

export function referenceHandlers(data: AllReferences = makeReferenceData()) {
  return [http.get(api("/api/references"), () => HttpResponse.json(data))];
}

export function notificationHandlers(items: Notification[] = []) {
  const page = paginatedNotifications(items);
  return [
    http.get(api("/api/v1/notifications"), () => HttpResponse.json(page)),
    http.get(api("/api/v1/notifications/recent"), () => HttpResponse.json(page)),
    http.get(api("/api/v1/notifications/unread-count"), () =>
      HttpResponse.json({ unread_count: page.unread_count }),
    ),
    http.post(api("/api/v1/notifications/mark-read"), () => HttpResponse.json({ updated: 1 })),
    http.post(api("/api/v1/notifications/delete"), () => HttpResponse.json({ deleted: 1 })),
  ];
}

export function onboardingHandlers(status: OnboardingStatusResponse = onboardingStatusFixture()) {
  return [
    http.get(api("/api/auth/onboarding-status"), () => HttpResponse.json(status)),
    http.post(api("/api/auth/onboarding/:key"), () => HttpResponse.json(status)),
    http.post(api("/api/auth/onboarding/:key/skip"), () => HttpResponse.json(status)),
    http.post(api("/api/auth/onboarding/skip-all"), () => HttpResponse.json(status)),
  ];
}

/**
 * An account's finisher and posting slots, as the composer reads them: no
 * finisher saved, and no free slot ahead unless a test says otherwise.
 */
export function accountPublishingHandlers({ upcoming = [] as string[] } = {}) {
  return [
    http.get(api("/api/accounts/:id/publish-prefs"), ({ params }) =>
      HttpResponse.json({
        connection_id: params.id,
        supported: true,
        finisher_enabled: false,
        finisher_text: null,
        finisher_delay_seconds: null,
        finisher_min_parts: 2,
      }),
    ),
    http.get(api("/api/accounts/:id/slots"), ({ params }) =>
      HttpResponse.json({ connection_id: params.id, slots: [], source: "default", tz: "UTC", upcoming }),
    ),
  ];
}

/**
 * The user's skills, as every agent composer's `/` menu reads them: none unless a
 * test says otherwise (the wire shape of GET /api/skills).
 */
export function skillHandlers({ skills = [] as Record<string, unknown>[] } = {}) {
  return [http.get(api("/api/skills"), () => HttpResponse.json({ skills, limit: 50 }))];
}

/** The user's elements, as every agent composer's `$` menu reads it: empty unless a test says otherwise. */
export function elementsHandlers({ items = [] as Record<string, unknown>[] } = {}) {
  return [http.get(api("/api/elements"), () => HttpResponse.json({ items, limit: 100 }))];
}

/** The user's tool connectors, as the composer's `@` menu and Connectors tab read them: none unless a test says otherwise. */
export function toolConnectionHandlers({ connections = [] as Record<string, unknown>[] } = {}) {
  return [http.get(api("/api/tool-connectors/connections"), () => HttpResponse.json({ connections, limit: 10 }))];
}

/** The server's link to Postory Cloud (read on an own server's Home): unlinked, and the reader not its owner. */
export function cloudLinkHandlers(link: Partial<CloudLink> = {}) {
  const view: CloudLink = {
    linked: false, url: "https://postory.io", from_env: false, account: null, accounts: [], use_ai: false, ai_choice: false,
    own_ai_key: false, sync_content: true, linked_at: null, synced_at: null, error: null, error_at: null,
    refused_count: 0, refused: [], ...link,
  };
  return [http.get(api("/api/cloud-link"), () => HttpResponse.json(view))];
}

/** Everything in this module with default state. */
export const accountHandlers = [
  ...authHandlers(),
  ...connectorHandlers(),
  ...referenceHandlers(),
  ...notificationHandlers(),
  ...onboardingHandlers(),
  ...accountPublishingHandlers(),
  ...skillHandlers(),
  ...elementsHandlers(),
  ...toolConnectionHandlers(),
  ...cloudLinkHandlers(),
];
