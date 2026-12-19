/**
 * Harness for the `/studio/[id]` integration suites (TEST_PLAN §30 · 3.9).
 *
 * The page consumes six contexts and talks to nine endpoints, so without a kit
 * every case would open with 40 lines of scaffolding and the assertion would be
 * invisible. Everything here is a SEAM, never a subject:
 *
 *  - wire builders emit the real snake_case `BackendSessionDetail`, so MSW
 *    serves what FastAPI serves and `transformSessionDetail` runs for real;
 *  - handlers are scripted, not stubbed at the service module, so `apiRequest`'s
 *    own status classification (`ApiError`, `isLimitErrorDetail`) is exercised;
 *  - the tip engine is silenced through its real localStorage tracker rather
 *    than a module mock — a random tip bubble would make every DOM count flaky.
 */
import { render, screen, waitFor, type RenderResult } from "@testing-library/react";
import type userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import type { ReactElement, ReactNode } from "react";
import { http, HttpResponse, type HttpResponseResolver } from "msw";
import type { MockInstance } from "vitest";

import { HistoryProvider } from "@/contexts/HistoryContext";
import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext";
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile";
import type { UserResponse } from "@/types/auth";
import type { AllReferences } from "@/types/reference";

import { TIPS } from "@/components/chat/tips/tipDefinitions";
import { IntlWrapper, makeAuthValue, makeReferenceValue } from "@/test/render/providers";
import { AuthContext } from "@/contexts/AuthContext";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { makeUser } from "@/test/factories/user";
import { makeReferenceData } from "@/test/factories/reference";
import { api } from "@/test/msw/base";
import { backendIso, AT_DATE } from "@/test/support/time";

/* ------------------------------------------------------------------ *
 * Wire shapes — snake_case, exactly what `GET /api/sessions/{id}` sends
 * ------------------------------------------------------------------ */

export interface WireMessage {
  type: "user" | "agent" | "post" | "thought" | "tool_call" | "error";
  content: string;
  timestamp: string;
  tool_name?: string;
  kb_sources?: unknown[] | null;
  generated_post?: { post: string };
}

export const SESSION_ID = "sess-1";

let msgSeq = 0;
function ts(): string {
  return backendIso(new Date(AT_DATE.getTime() + msgSeq++ * 1000));
}

export const wire = {
  user: (content: string): WireMessage => ({ type: "user", content, timestamp: ts() }),
  agent: (content: string, extra: Partial<WireMessage> = {}): WireMessage => ({
    type: "agent",
    content,
    timestamp: ts(),
    ...extra,
  }),
  tool: (toolName: string): WireMessage => ({
    type: "tool_call",
    content: toolName,
    tool_name: toolName,
    timestamp: ts(),
  }),
  thought: (content: string): WireMessage => ({ type: "thought", content, timestamp: ts() }),
  error: (content: string): WireMessage => ({ type: "error", content, timestamp: ts() }),
};

export interface WirePost {
  id: string;
  post: string;
  parts: string[] | null;
  is_thread: boolean;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  parent_id: string | null;
  model: string | null;
  db_post_id: string | null;
  topic_tag: string | null;
  community_id: string | null;
  share_with_followers: boolean;
  is_ghost: boolean;
  social_connection_id: string | null;
  per_connection_settings: Record<string, unknown>;
}

export function wirePost(id: string, overrides: Partial<WirePost> = {}): WirePost {
  return {
    id,
    post: `Post ${id}`,
    parts: null,
    is_thread: false,
    created_at: backendIso(AT_DATE),
    updated_at: backendIso(AT_DATE),
    archived_at: null,
    parent_id: null,
    model: null,
    db_post_id: null,
    topic_tag: null,
    community_id: null,
    share_with_followers: true,
    is_ghost: false,
    social_connection_id: null,
    per_connection_settings: {},
    ...overrides,
  };
}

export interface WireSession {
  id: string;
  created_at: string;
  messages: WireMessage[];
  latest_post: { post: string } | null;
  posts: WirePost[];
  archived_posts: WirePost[];
  selected_post_id: string | null;
  selected_post_ids?: string[];
  parsed_content: string | null;
  web_search_result: string | null;
  web_search_sources: string[] | null;
  kb_sources: unknown[] | null;
  surface: "posts" | "assistant";
  mode: { slug: string; name: string } | null;
  post_type: { slug: string; name: string } | null;
  model: { slug: string; name: string; picked?: boolean } | null;
  char_limit: number | null;
  languages: { slug: string; name: string }[] | null;
  social_connection_id: string | null;
  social_connection_platform: string | null;
  social_connection_username: string | null;
  social_connection_avatar_url: string | null;
  is_owner: boolean;
  owner_name: string | null;
  owner_avatar_url: string | null;
}

export function wireSession(overrides: Partial<WireSession> = {}): WireSession {
  return {
    id: SESSION_ID,
    created_at: backendIso(AT_DATE),
    messages: [],
    latest_post: null,
    posts: [],
    archived_posts: [],
    selected_post_id: null,
    parsed_content: null,
    web_search_result: null,
    web_search_sources: null,
    kb_sources: null,
    surface: "posts",
    mode: { slug: "auto", name: "Auto" },
    post_type: null,
    model: { slug: "claude-sonnet", name: "Claude Sonnet" },
    char_limit: null,
    languages: null,
    social_connection_id: null,
    social_connection_platform: null,
    social_connection_username: null,
    social_connection_avatar_url: null,
    is_owner: true,
    owner_name: null,
    owner_avatar_url: null,
    ...overrides,
  };
}

/** The `GET …/task` body. `status` drives every branch of the poll loop. */
export function wireTask(
  status: "none" | "processing" | "completed" | "failed",
  extra: { task_id?: string | null; error?: string | null } = {},
) {
  return {
    status,
    task_id: extra.task_id ?? (status === "processing" ? "t1" : null),
    error: extra.error ?? null,
  };
}

/* ------------------------------------------------------------------ *
 * Scripted handlers
 * ------------------------------------------------------------------ */

export interface SessionRoutes {
  /** Bodies returned by `GET /api/sessions/:id`, in order; last one repeats. */
  session: WireSession | WireSession[];
  /** Bodies returned by `GET /api/sessions/:id/task`, in order; last repeats. */
  task?: ReturnType<typeof wireTask> | ReturnType<typeof wireTask>[];
}

interface Counters {
  session: number;
  task: number;
}

export interface SessionHandlerSet {
  handlers: ReturnType<typeof http.get>[];
  calls: Counters;
}

function pick<T>(script: T | T[], index: number): T {
  if (!Array.isArray(script)) return script;
  return script[Math.min(index, script.length - 1)];
}

/**
 * `GET :id` + `GET :id/task` driven by an ordered script.
 *
 * A poll test is only meaningful if consecutive ticks can return DIFFERENT
 * bodies (processing → completed), and only trustworthy if the number of ticks
 * is observable — hence the counters.
 */
/** The one free slot every card's queue-time read answers (far ahead, so never in the past). */
export const QUEUE_SLOT_AT = "2099-01-05T09:00:00Z";

export function sessionHandlers({ session, task = wireTask("none") }: SessionRoutes): SessionHandlerSet {
  const calls: Counters = { session: 0, task: 0 };
  return {
    calls,
    handlers: [
      http.get(api(`/api/sessions/${SESSION_ID}`), () =>
        HttpResponse.json(pick(session, calls.session++)),
      ),
      http.get(api(`/api/sessions/${SESSION_ID}/task`), () =>
        HttpResponse.json(pick(task, calls.task++)),
      ),
      // The header's Share reads whether the chat is public: private here.
      http.get(api(`/api/sessions/${SESSION_ID}/share-link`), () => HttpResponse.json({ link: null })),
      // A card's Queue reads its time and sends only on an answer with a slot (
      // an empty answer sends nothing; a moved time sends nothing): one fixed free slot,
      // the same on every read, for every account asked.
      http.get(api(`/api/sessions/${SESSION_ID}/posts/:postId/queue-time`), ({ request }) => {
        const at = QUEUE_SLOT_AT;
        const ids = new URL(request.url).searchParams.getAll("connection_ids");
        return HttpResponse.json({ at, times: ids.map((connection_id) => ({ connection_id, at })) });
      }),
    ],
  };
}

/** `POST …/messages` returning a task id + the session snapshot. */
export function sendHandler(
  taskId: string | null,
  session: WireSession = wireSession(),
): ReturnType<typeof http.post> {
  return http.post(api(`/api/sessions/${SESSION_ID}/messages`), () =>
    HttpResponse.json({ task_id: taskId, session }),
  );
}

/** `POST …/messages` whose resolver is written by the test (failure branches). */
export function sendResolver(resolver: HttpResponseResolver): ReturnType<typeof http.post> {
  return http.post(api(`/api/sessions/${SESSION_ID}/messages`), resolver);
}

export function cancelHandler(resolver?: HttpResponseResolver): ReturnType<typeof http.post> {
  return http.post(
    api(`/api/sessions/${SESSION_ID}/task/cancel`),
    resolver ?? (() => HttpResponse.json({ status: "cancelled" })),
  );
}

export function selectPostHandler(session: WireSession): ReturnType<typeof http.post> {
  return http.post(api(`/api/sessions/${SESSION_ID}/select-post`), () => HttpResponse.json(session));
}

export function deletePostHandler(resolver: HttpResponseResolver): ReturnType<typeof http.delete> {
  return http.delete(api(`/api/sessions/${SESSION_ID}/posts/:postId`), resolver);
}

/* ------------------------------------------------------------------ *
 * Render
 * ------------------------------------------------------------------ */

/**
 * Every tip is marked "already shown to its cap" so `useTipEngine` selects
 * nothing. Without this a `Math.random()` roll inserts a TipBubble into the
 * message list and any "renders N bubbles" assertion becomes a coin flip.
 */
export function silenceTips(): void {
  const tips: Record<string, { showCount: number; lastShownAt: number }> = {};
  for (const tip of TIPS) tips[String(tip.id)] = { showCount: 999, lastShownAt: Date.now() };
  localStorage.setItem(
    "postory:tips-tracker",
    JSON.stringify({ lastShownAt: Date.now(), tips }),
  );
}

export interface ChatRenderOptions {
  user?: UserResponse | null;
  isMobile?: boolean;
  /** Wrap in `<StrictMode>` — the double-mount guard for the handover key. */
  strict?: boolean;
  /** `/api/references` as this page reads it (e.g. a `defaultModelSlug`). */
  references?: Partial<AllReferences>;
}

/**
 * The six providers `app/(protected)/studio/[id]/page.tsx` consumes. `PublishTaskProvider` and
 * `ProcessingSessionProvider` are omitted on purpose: both contexts carry a
 * default value, and mounting the real publish provider would start two polling
 * intervals that have nothing to do with this page.
 */
export function ChatProviders({
  children,
  user,
  isMobile = false,
  references,
}: {
  children: ReactNode;
  user?: UserResponse | null;
  isMobile?: boolean;
  references?: Partial<AllReferences>;
}) {
  const auth = makeAuthValue({ user: user === undefined ? makeUser() : user });
  const refs = makeReferenceValue({ data: makeReferenceData(references) });
  return (
    <IntlWrapper>
      <AuthContext.Provider value={auth}>
        <ReferenceDataContext.Provider value={refs}>
          <IsMobileOverrideProvider value={isMobile}>
            <MobileSidebarProvider toggleMobile={() => {}}>
              <HistoryProvider>{children}</HistoryProvider>
            </MobileSidebarProvider>
          </IsMobileOverrideProvider>
        </ReferenceDataContext.Provider>
      </AuthContext.Provider>
    </IntlWrapper>
  );
}

export function renderChatPage(ui: ReactElement, options: ChatRenderOptions = {}): RenderResult {
  silenceTips();
  const { user, isMobile, references } = options;
  return render(ui, {
    wrapper: ({ children }) => (
      <ChatProviders user={user} isMobile={isMobile} references={references}>
        {children}
      </ChatProviders>
    ),
  });
}

/* ------------------------------------------------------------------ *
 * Assertion helpers
 * ------------------------------------------------------------------ */

/** One poll interval, from `TASK_POLL_INTERVAL_MS` in the page. */
export const POLL_INTERVAL_MS = 2000;
/** Long enough for two poll ticks — RTL's 1 s default is shorter than one. */
export const POLL_WAIT_MS = 7000;
/** Per-test budget when a case has to sit through real poll ticks. */
export const POLL_TEST_MS = 25000;

export function waitForPoll(cb: () => void, timeout = POLL_WAIT_MS) {
  return waitFor(cb, { timeout, interval: 40 });
}

/** Sit out more than a full poll interval — the "and then nothing happened" leg. */
export function idle(ms = POLL_INTERVAL_MS + 400): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Product analytics calls for one event name. the analytics library is mocked globally in setup. */
export function captured(event: string): unknown[][] {
  const capture = analytics.capture as unknown as { mock: { calls: unknown[][] } };
  return capture.mock.calls.filter((c) => c[0] === event).map((c) => c.slice(1));
}

/**
 * `console.error` calls the APP made, ignoring anything React/jsdom logged.
 *
 * The negative assertions in this domain ("a plan limit must not be reported")
 * are about `ErrorReporter` forwarding to product analytics Error Tracking, and every
 * such call site in the page starts with one of these prefixes.
 */
export function appConsoleErrors(spy: MockInstance): string[] {
  return spy.mock.calls
    .map((c) => String(c[0]))
    .filter((m) => m.startsWith("Failed to") || m.startsWith("[handleSendMessage]"));
}

/** Type into the composer and press Enter — the only send path with a stable handle. */
export async function sendMessageAs(
  user: ReturnType<typeof userEvent.setup>,
  text: string,
): Promise<void> {
  const box = screen.getByPlaceholderText(/Ask to refine/i);
  await user.click(box);
  await user.paste(text);
  await user.keyboard("{Enter}");
}

/** The composer's send/stop button — icon-only, so it has no accessible name. */
export function stopButton(): HTMLButtonElement {
  const icon = document.querySelector("svg.lucide-square");
  const button = icon?.closest("button");
  if (!button) throw new Error("stopButton: the composer is not in its loading state");
  return button as HTMLButtonElement;
}
