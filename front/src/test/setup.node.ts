/**
 * Setup for the `node` vitest project — the DOM-free half of the suite.
 *
 * Why this file exists: `environment: "jsdom"` was applied to every test file,
 * including pure-logic ones that never touch the DOM. Measured on a probe of 24
 * files containing nothing but `expect(1+1).toBe(2)`, jsdom construction cost
 * 383 s of thread time against 226 ms for `node` — and the suite pays that per
 * file, because each file gets a fresh environment.
 *
 * This is `setup.ts` with every DOM-dependent line removed: no `jest-dom`
 * matchers, no Testing Library `cleanup()`, no `window`/`Element` polyfills, no
 * `localStorage`. What remains is the part a pure-logic test can still depend
 * on — MSW, and the two module mocks — so a service test that happens to fetch
 * or to import a module that pulls `next/navigation` keeps working.
 *
 * A file that turns out to need the DOM fails loudly here (`window is not
 * defined`) rather than silently degrading. Move it back to the jsdom project by
 * deleting its entry from NODE_PROJECT_FILES in vitest.config.mts.
 */
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";

import { resetRequestRecorders } from "./msw/record";
import { server } from "./msw/server";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "./factories/networks";
import { CLOUD_TESTS } from "./cloudTests";

// --- The open edition ------------------------------------------------------ //
// As setup.ts: its copy skips the tests that say what only the cloud edition does.
beforeEach((context) => {
  if (CLOUD_TESTS.has(`${context.task.file.name.replace(/^.*\/front\//, "")}::${context.task.name}`)) context.skip();
});

// --- Network registry ------------------------------------------------------ //
// The page fetches GET /api/networks once; tests start with it loaded (the
// backend's frozen copy), so a limit lookup answers 280 / 500 / 300 as live.
// A test that empties the store gets it back after.
setNetworksCatalog(networksCatalog());
afterEach(() => setNetworksCatalog(networksCatalog()));

// --- MSW ------------------------------------------------------------------ //
// Same contract as setup.ts: an un-stubbed call fails the test naming the URL.
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  resetRequestRecorders();
  server.resetHandlers();
});
afterAll(() => server.close());

// --- next/navigation ------------------------------------------------------- //
// Mirrors setup.ts. A pure-logic module can still sit downstream of an import
// that reaches next/navigation, and the real one throws outside a Next runtime.
export const mockRouter = {
  push: vi.fn(), replace: vi.fn(), refresh: vi.fn(),
  back: vi.fn(), forward: vi.fn(), prefetch: vi.fn(),
};

export const mockNavigation = {
  pathname: "/",
  searchParams: new URLSearchParams(),
  params: {} as Record<string, string | string[]>,
};

vi.mock("next/navigation", () => ({
  useRouter: () => mockRouter,
  usePathname: () => mockNavigation.pathname,
  useSearchParams: () => mockNavigation.searchParams,
  useParams: () => mockNavigation.params,
  redirect: vi.fn(),
  notFound: vi.fn(),
}));

afterEach(() => {
  mockNavigation.pathname = "/";
  mockNavigation.searchParams = new URLSearchParams();
  mockNavigation.params = {};
});

// --- product analytics --------------------------------------------------------------- //
vi.mock("@/lib/analytics", () => ({
  default: {
    init: vi.fn(), capture: vi.fn(), captureException: vi.fn(),
    identify: vi.fn(), reset: vi.fn(), register: vi.fn(), flush: vi.fn(),
    opt_in_capturing: vi.fn(), opt_out_capturing: vi.fn(),
    has_opted_in_capturing: vi.fn(), has_opted_out_capturing: vi.fn(),
    startSessionRecording: vi.fn(), stopSessionRecording: vi.fn(), sessionRecordingStarted: vi.fn(),
    set_config: vi.fn(), get_session_id: vi.fn(), config: {},
    __loaded: false,
  },
}));
