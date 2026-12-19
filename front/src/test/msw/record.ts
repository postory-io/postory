/**
 * Request recording.
 *
 * `expect(spy).toHaveBeenCalled()` on a mocked service proves nothing about the
 * wire. These record the REAL request MSW saw — method, url, search params,
 * headers, parsed body — so a test can assert the whole thing, which is the only
 * way to catch "we sent `scheduledAt` where the backend wants `scheduled_at`".
 *
 * Recorders are torn down automatically in `setup.ts`'s afterEach; `stop()` is
 * there for tests that want to stop recording mid-test.
 */
import { server } from "./server";

export interface RecordedRequest {
  method: string;
  url: string;
  /** Path only, no origin or query — the thing you actually want to assert on. */
  path: string;
  searchParams: Record<string, string>;
  headers: Record<string, string>;
  /** Parsed JSON body, or `undefined` for GET/DELETE and non-JSON bodies. */
  jsonBody?: unknown;
  /** Raw text body when it was not JSON (form posts, uploads). */
  textBody?: string;
}

type Listener = Parameters<typeof server.events.on<"request:start">>[1];

const active = new Set<() => void>();

async function toRecord(request: Request): Promise<RecordedRequest> {
  const url = new URL(request.url);
  const record: RecordedRequest = {
    method: request.method,
    url: request.url,
    path: url.pathname,
    searchParams: Object.fromEntries(url.searchParams.entries()),
    headers: Object.fromEntries(request.headers.entries()),
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    const text = await request.clone().text();
    if (text) {
      try {
        record.jsonBody = JSON.parse(text);
      } catch {
        record.textBody = text;
      }
    }
  }
  return record;
}

export interface RequestRecorder {
  /** Every request seen so far, oldest first. Await it — bodies are async. */
  all(): Promise<RecordedRequest[]>;
  /** Only requests whose path contains `fragment` (or matches the RegExp). */
  matching(fragment: string | RegExp): Promise<RecordedRequest[]>;
  /** How many requests matched — the assertion behind every "must not charge". */
  count(fragment?: string | RegExp): Promise<number>;
  /** Stop recording. Called for you in afterEach. */
  stop(): void;
}

/**
 * Record every request MSW handles until the test ends.
 *
 *   const requests = captureRequests();
 *   await user.click(save);
 *   expect(await requests.count("/api/posts")).toBe(1);
 */
export function captureRequests(): RequestRecorder {
  const pending: Promise<RecordedRequest>[] = [];
  const listener: Listener = ({ request }) => {
    pending.push(toRecord(request));
  };
  server.events.on("request:start", listener);
  const stop = () => {
    server.events.removeListener("request:start", listener);
    active.delete(stop);
  };
  active.add(stop);

  const all = () => Promise.all(pending);
  const match = (r: RecordedRequest, f: string | RegExp) =>
    typeof f === "string" ? r.path.includes(f) : f.test(r.path);

  return {
    all,
    async matching(fragment) {
      return (await all()).filter((r) => match(r, fragment));
    },
    async count(fragment) {
      const records = await all();
      return fragment === undefined ? records.length : records.filter((r) => match(r, fragment)).length;
    },
    stop,
  };
}

/**
 * A counter for one path. Cheaper to read at the assertion site than
 * `captureRequests` when all you need is "exactly one POST /reconcile".
 */
export function requestSpy(fragment: string | RegExp) {
  const recorder = captureRequests();
  return {
    count: () => recorder.count(fragment),
    requests: () => recorder.matching(fragment),
    stop: recorder.stop,
  };
}

let lastRequestAt = 0;
server.events.on("request:start", () => {
  lastRequestAt = Date.now();
});

/**
 * Wait until no request has started for `quietMs` (at most `maxMs`). An earlier test's chain that outlived it — a
 * send whose reads answer after its unmount, a retry after its pause — otherwise lands in the next test's
 * `captureRequests` (open CI 12-19: an unverified "asks nothing" saw the previous test's active-task + POST /sessions).
 */
export async function quietNetwork(quietMs = 150, maxMs = 3000): Promise<void> {
  const until = Date.now() + maxMs;
  while (Date.now() - lastRequestAt < quietMs && Date.now() < until) {
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
}

/** Called by setup.ts — never call this from a test. */
export function resetRequestRecorders(): void {
  for (const stop of [...active]) stop();
}

/**
 * A handler body that returns each response in turn, then repeats the last one
 * forever. Required by every poll test ("pending, pending, then confirmed").
 */
export function sequence<T>(...responses: T[]): () => T {
  let i = 0;
  return () => {
    const value = responses[Math.min(i, responses.length - 1)];
    i++;
    return value;
  };
}
