import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";

// Every findBy*/waitFor waits up to 5 s, not Testing Library's 1 s default: under
// the full suite's parallel jsdom load a render that takes 300 ms alone can take
// over a second, and a random test failed each full run. Well
// inside the jsdom project's 30 s testTimeout (vitest.config.mts). A wait on a
// real poll tick sets its own, longer timeout; a wait that proves something does
// NOT take long (oauth-coop-handshake's 1 s < CLAIM_WAIT_MS) keeps its own.
configure({ asyncUtilTimeout: 5000 });

import { flushPendingCaptures } from "@/lib/analyticsReady";
import { restoreBrowserFakes } from "./fakes/browser";
import { resetRequestRecorders } from "./msw/record";
import { server } from "./msw/server";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "./factories/networks";
import { CLOUD_TESTS } from "./cloudTests";

// --- The open edition ------------------------------------------------------ //
// Its copy holds a list of tests that say what only the cloud edition does (prices, limits, the hosted
// edition's site): the export fills it. Empty here.
beforeEach((context) => {
  if (CLOUD_TESTS.has(`${context.task.file.name.replace(/^.*\/front\//, "")}::${context.task.name}`)) context.skip();
});

// --- Network registry ------------------------------------------------------ //
// The page fetches GET /api/networks once; tests start with it loaded (the
// backend's frozen copy), so a limit lookup answers 280 / 500 / 300 as live.
// A test that empties the store gets it back after.
setNetworksCatalog(networksCatalog());
afterEach(() => setNetworksCatalog(networksCatalog()));

// sonner and vaul put their stylesheets into the page on import, and jsdom matches every rule on each
// getByRole({ name }): 12% of the composer files' time. No app style is loaded here (`css: false`).
beforeEach(() => {
  document.head.querySelectorAll("style").forEach((style) => style.remove());
});

// --- Tabs ----------------------------------------------------------------- //
// This file's tabs hear each other and no other file's. Vitest runs files in worker threads of one process, and
// Node's BroadcastChannel reaches all of them: another file's turn on the same chat, or its save of the same
// post, made this file's page read again, and its scripted answers came one read early.
const SharedChannel = globalThis.BroadcastChannel;
const FILE_TABS = crypto.randomUUID();
globalThis.BroadcastChannel = class extends SharedChannel {
  constructor(name: string) {
    super(`${name}:${FILE_TABS}`);
  }
};

// --- MSW ------------------------------------------------------------------ //
// onUnhandledRequest: "error" is the point of the whole setup — an un-stubbed
// call fails the test naming the URL instead of hanging until the timeout.
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  // Detach any request recorders (record.ts) and restore browser fakes
  // (fakes/browser.ts) FIRST: server.resetHandlers() drops per-test handlers but
  // does NOT remove the `request:start` event listeners a recorder installs, so a
  // leaked recorder would keep counting into the next test. Both modules document
  // this call site — never call them from a test.
  resetRequestRecorders();
  restoreBrowserFakes();
  server.resetHandlers();
  cleanup();
});
afterAll(() => server.close());

// --- Browser APIs jsdom does not implement (Radix / vaul / framer-motion) --- //
globalThis.ResizeObserver ??= class {
  observe() {} unobserve() {} disconnect() {}
} as never;
globalThis.IntersectionObserver ??= class {
  observe() {} unobserve() {} disconnect() {} takeRecords() { return []; }
  root = null; rootMargin = ""; thresholds = [];
} as never;
window.matchMedia ??= ((q: string) => ({
  matches: false, media: q, onchange: null,
  addListener() {}, removeListener() {},
  addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
})) as never;
// jsdom ships `CSS` with only `escape`, so a bare `CSS.supports(...)` feature
// probe throws. `false` is the honest answer for jsdom and is also the branch
// worth exercising: ThreadComposer's autosize falls back to measuring
// scrollHeight when `field-sizing` is unsupported.
globalThis.CSS ??= {} as never;
globalThis.CSS.supports ??= (() => false) as never;
// Keep a feature-detected fallback for jsdom versions without PointerEvent, so
// `fireEvent.pointerDown(el, {
// pointerType: "touch" })` would arrive without a pointerType and every
// touch-vs-mouse branch (ui/tooltip.tsx, the timing heatmaps) would read as a
// mouse. MouseEvent carries the coordinates those handlers use.
globalThis.PointerEvent ??= class extends MouseEvent {
  pointerType: string;
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerType = init.pointerType ?? "mouse";
  }
} as never;
Element.prototype.scrollIntoView ??= () => {};
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.setPointerCapture ??= () => {};
Element.prototype.releasePointerCapture ??= () => {};

// --- next/navigation ------------------------------------------------------- //
// One shared router double; tests import `mockRouter` to assert on navigation.
export const mockRouter = {
  push: vi.fn(), replace: vi.fn(), refresh: vi.fn(),
  back: vi.fn(), forward: vi.fn(), prefetch: vi.fn(),
};

// Mutable navigation state the mocked hooks read from at call time. Tests drive
// it through the setters below (setPathname/setSearchParams/setRouteParams) and
// it is reset to a clean "/" in afterEach, so a query param one test sets can
// never leak into the next and silently flip a branch.
export const mockNavigation = {
  pathname: "/",
  searchParams: new URLSearchParams(),
  params: {} as Record<string, string | string[]>,
};

export function setPathname(pathname: string) {
  mockNavigation.pathname = pathname;
}
export function setSearchParams(
  params: Record<string, string> | URLSearchParams | string,
) {
  mockNavigation.searchParams =
    params instanceof URLSearchParams ? params : new URLSearchParams(params);
}
export function setRouteParams(params: Record<string, string | string[]>) {
  mockNavigation.params = params;
}

vi.mock("next/navigation", () => ({
  useRouter: () => mockRouter,
  usePathname: () => mockNavigation.pathname,
  useSearchParams: () => mockNavigation.searchParams,
  useParams: () => mockNavigation.params,
  redirect: vi.fn(),
  notFound: vi.fn(),
}));

// --- A language's texts ----------------------------------------------------- //
// A browser fetches them as static files of the build (lib/i18n/localeFile.ts); a test has no such files, so it
// reads them from disk, as the server does.
vi.mock("@/lib/i18n/localeFile", async () => {
  const { readFile } = await import("node:fs/promises");
  return { readLocaleFile: vi.fn(async (file: string) => JSON.parse(await readFile(`${process.cwd()}/src/locales/${file}`, "utf8"))) };
});

// --- product analytics --------------------------------------------------------------- //
// Methods mirror what AnalyticsProvider / ErrorReporter / AuthContext actually
// call: init, capture, __loaded, the consent opt-in/opt-out pair the consent
// tests assert on, and the session-recording pair the admin replay policy uses.
// has_opted_* return undefined (falsy), matching a fresh SDK.
//
// Keep this list a superset of `grep -roE "Product analytics\.[a-zA-Z_]+" src`. A method
// the app calls but the mock omits is a TypeError at runtime, and the one in
// `handleUserData` lands in the auth bootstrap's catch — which reads it as a
// backend outage and spins for the full 62s retry ladder instead of failing
// loudly (that is exactly how the missing stopSessionRecording showed up).
vi.mock("@/lib/analytics", () => ({
  default: {
    init: vi.fn(), capture: vi.fn(), captureException: vi.fn(),
    identify: vi.fn(), reset: vi.fn(), register: vi.fn(), flush: vi.fn(),
    opt_in_capturing: vi.fn(), opt_out_capturing: vi.fn(),
    has_opted_in_capturing: vi.fn(), has_opted_out_capturing: vi.fn(),
    startSessionRecording: vi.fn(), stopSessionRecording: vi.fn(), sessionRecordingStarted: vi.fn(),
    set_config: vi.fn(), get_session_id: vi.fn(), config: {},
    // undefined = flags not loaded, which `lib/oauthLaunch` reads as ON.
    isFeatureEnabled: vi.fn(),
    __loaded: false,
  },
}));

// Mount-time captures go through `captureWhenReady`, which queues until
// AnalyticsProvider's init `loaded` callback flushes it. No component test mounts
// that provider, so mark the queue open here — otherwise every mount-time event
// would sit in the queue and assertions on analytics.capture would see nothing.
flushPendingCaptures();

// jsdom has no localStorage quota errors; safeStorage handles them, but tests
// must start from a clean slate.
afterEach(() => { localStorage.clear(); sessionStorage.clear(); });

// Reset navigation state so each test starts at "/" with empty params/query.
afterEach(() => {
  mockNavigation.pathname = "/";
  mockNavigation.searchParams = new URLSearchParams();
  mockNavigation.params = {};
});
