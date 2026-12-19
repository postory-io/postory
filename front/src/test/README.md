# Frontend test foundation

Everything shared by the front-end suites lives here. Import from the stable paths below;
you should never need to read the source to use any of it.

Run: `npx vitest run <path>` in `front/`
Types: `cd front && npx next typegen && node scripts/typecheck-build.mjs` (a plain `tsc` stops on old test-file errors)

---

## 1. Import map

| What | Path |
|---|---|
| Data factories (all) | `@/test/factories` |
| One factory module | `@/test/factories/{user,connectors,posts,scheduling,calendar,billing,usage,reference,misc,errors,backend,home,networks}` |
| Default render (intl only) | `@/test/render` |
| Auth / reference-data / composed render | `@/test/render/{auth,providers}` |
| Calendar-gate render | `@/test/render/calendarGate` |
| MSW server + base url | `@/test/msw/server`, `@/test/msw/base` |
| MSW handler packs | `@/test/msw/handlers` (or `@/test/msw/handlers/{account,billing,posts,scheduledPosts,calendar,showcase}`) |
| Request recording | `@/test/msw/record` |
| Clock + wire timestamps | `@/test/support/time` |
| Env / deferred / ids | `@/test/support/{env,deferred,ids}` |
| Tab visibility (anything that pauses while hidden) | `@/test/support/visibility` |
| The text of a Hint/Tooltip on an element (`hintOf`) | `@/test/support/hint` |
| Backend source + contracts | `@/test/support/backend` |
| A URL through Next's own redirect matcher | `@/test/support/nextRedirects` |
| Browser / file / canvas / xhr / storage / toast / telemetry fakes | `@/test/fakes/{browser,files,canvas,xhr,storage,toast,telemetry}` |
| Navigation + theme controls | `@/test/setup` |

`@/test/...` resolves through `tsconfig` paths; relative imports work too.

---

## 2. What `setup.ts` does for every test, automatically

- **MSW** is listening with the full default handler set and `onUnhandledRequest: "error"`.
  An endpoint nobody declared fails the test naming the URL — that is the signal, not a nuisance.
  Handlers reset after each test.
- **jsdom gaps** filled: `ResizeObserver`, `IntersectionObserver`, `matchMedia`,
  `scrollIntoView`, pointer capture.
- **`next/navigation`** is mocked (see §5), **`next-themes`** is mocked, **the analytics library** is mocked.
- **The network registry** (`/api/networks`) is primed with `networksCatalog()`, so a text-limit
  lookup answers as it does once a page has fetched the catalog.
- **After each test**: `localStorage`/`sessionStorage` cleared, browser fakes restored,
  request recorders detached, navigation + theme state reset.

You do not need to undo any of that yourself.

---

## 3. Factories

Plain builders. Every field has a default, every builder takes a partial override, ids are unique
per call. Nothing touches the network or the DOM.

```ts
import { makeUser, makeXConnector, makePost, makeScheduledPost } from "@/test/factories";

const user = makeUser({ email: "a@example.com" });
const x = makeXConnector({ platform_username: "tester" });
const post = makePost({ content: "hello" });
```

### Domain (camelCase) vs wire (snake_case)

- `makePost` / `makeScheduledPost` / `calendarPostItem` produce the **FE domain shape** —
  what `transformPost()` outputs and components consume.
- `backendPost` / `backendScheduledPost`
  (`@/test/factories/backend`) produce the **snake_case wire shape** the API sends.

They are written independently on purpose. If a transform test built its expectation from the
same helper that built its input, it would prove nothing.

### Timestamps — always through `backendIso`

```ts
import { backendIso, backendIsoMicro, AT, AT_DATE } from "@/test/support/time";
backendIso()        // "2026-07-15T10:30:00Z"      <- what FastAPI sends
backendIsoMicro()   // "2026-07-15T10:30:00.123456Z"
new Date().toISOString() // "….000Z"  <- a shape the backend NEVER sends. Don't.
```

`AT` = `2026-07-15T10:30:00Z` is the suite's canonical instant (mirrors the backend's `NOW`).

### Notable presets

| Module | Presets |
|---|---|
| `connectors` | `suspendedConnector`, `expiredConnector`, `reauthConnector`, `pausedConnector`, `processingConnector`, `threadsNoReplyPermission`, `makeLinkedInConnector` (paused platform) |
| `posts` | `makeThreadPost(parts)` (part 1 on the post, 2..N in `segments`), `makeGifMedia`, `makeVideoMedia` |
| `scheduling` | `publishingScheduledPost`, `failedScheduledPost`, `retryingScheduledPost`, `cancelRequestedScheduledPost`, `remindedScheduledPost`, `makeThreadScheduledPost` |
| `calendar` | `draftItem`, `reminderPost`, `failedPost`, `cancelledPost`, `publishedPost` |
| `billing` / `usage` | `subscriptionFixture`, `lapsedSubscription`, `usageFixture`, `metricUsage`, `usageMetrics`, `limitDetail`, `featureLockedDetail` |
| `networks` (direct import, not in the barrel) | `networksCatalog()` (the `/api/networks` body, a copy of `back/contracts/networks.json`), `xTextLimits("free" \| "premium" \| "unknown")` (an X connector's `text_limits`) |

### Errors (`@/test/factories/errors`)

Return `HttpResponse` objects for `server.use(...)`, so the **real** `apiRequest` classification runs:

```ts
server.use(http.post(api("/api/posts"), () => limitError("scheduled_posts_limit")));
server.use(http.get(api("/api/accounts"), () => xReauthError()));          // 409
server.use(http.get(api("/api/accounts"), () => nginxBadGateway()));       // HTML 502
```
Also: `fastapiValidationError(fields)` (422 array), `plainDetailError`, `unauthorizedError`,
`accountBlockedError` (403 **without** a `code` — the negative case for `isLimitErrorDetail`),
`serverError`, `networkError`.

---

## 4. MSW

```ts
import { server } from "@/test/msw/server";
import { api } from "@/test/msw/base";
import { usageHandlers, showcaseHandler } from "@/test/msw/handlers";
```

Defaults for the whole API surface are already installed. Handler packs are functions taking
the state to serve. Override per test:

```ts
server.use(...usageHandlers(usageFixture({ /* … */ })));
```

### Recording requests

```ts
import { captureRequests, requestSpy, sequence } from "@/test/msw/record";

const requests = captureRequests();
await user.click(save);
const [req] = await requests.matching("/api/posts");
expect(req.jsonBody).toEqual({ content: "hi" });
expect(await requests.count("/api/posts/publish")).toBe(0);   // "must not publish"
```
Recorders detach automatically after the test. `sequence(a, b, c)` returns each value in turn
then repeats the last — for poll tests.

### Gotcha: the 700 ms GET retry

`apiRequest` retries an idempotent GET once after `setTimeout(700)` on 502/503/504, and on a
network error twice (700 ms, then 2 s — a GET that keeps failing costs `advance(2700)`). Assert it
with fake timers, or the case costs that much wall clock:

```ts
const clock = freezeAt();
const p = apiRequest("/api/accounts");
await advance(700);
await p;
clock.restore();
```

---

## 5. Rendering

```ts
import { renderWithProviders, screen, userEvent } from "@/test/render";   // intl only — the default
import { renderWithAuth, renderAnonymous } from "@/test/render/auth";
import { renderWith } from "@/test/render/providers";
import { renderWithCalendarGate } from "@/test/render/calendarGate";
```

- `renderWithProviders` wraps in the **real** `IntlProvider` with the **real** `en.json`, and
  `onError` **throws** — a key missing from every catalogue fails the test instead of rendering
  its raw id at the user. Deliberately provides nothing else.
- `renderWithAuth(ui, { user })` adds a real `AuthContext.Provider` with a controllable value and
  `vi.fn()` actions. `userStatus` is derived from a blocked user exactly as the real provider does.
  `renderAnonymous(ui)` and `renderWhileAuthLoading(ui)` cover the other two states.
- `renderWith(ui, { auth, referenceData, wrappers })` composes any subset and returns
  `{ auth, referenceData }` alongside the RTL result, so action spies are assertable.
- `renderWithCalendarGate(ui, { locked })` mounts the **real** `CalendarGateProvider` seeded through
  MSW. `locked` resolves **asynchronously** (the provider probes `/api/usage/me`) — use `waitFor`.
  When the gate is a seam rather than the subject, mock the module instead:

  ```ts
  const gate = vi.hoisted(() => ({ locked: false, blockWrite: vi.fn(() => false) }));
  vi.mock("@/contexts/CalendarGateContext", () => ({
    useCalendarGate: () => gate,
    CalendarGateProvider: ({ children }: { children: React.ReactNode }) => children,
  }));
  ```

### Navigation and theme

```ts
import { mockRouter, setPathname, setSearchParams, setRouteParams, mockTheme } from "@/test/setup";

setPathname("/app/calendar");
setSearchParams({ view: "week" });
render(...);
expect(mockRouter.push).toHaveBeenCalledWith("/app/posts");
```
All of it resets after each test.

---

## 6. Time and timezones — read this before writing a date test

```ts
import { freezeAt, advance, AT, zonedDateKey, zonedParts, describeInTz, SUITE_TZ } from "@/test/support/time";

const clock = freezeAt(AT);      // vi.useFakeTimers({ shouldAdvanceTime: false }) + setSystemTime
await advance(1000);
clock.restore();                 // ALWAYS — leaked fake timers make MSW requests hang forever
```

**The timezone cannot be changed at runtime.** `vitest.config.mts` uses `pool: "threads"`, and V8
latches the zone when the worker starts — assigning `process.env.TZ` inside a test changes the
variable and nothing else. A "five zones" sweep written that way runs five times in one zone and
proves nothing.

So:

- Assert with **`zonedDateKey(instant, tz)` / `zonedParts(instant, tz)`** — they name the zone at
  the assertion site and work in every runner. This is the default choice.
- Need the whole file in a zone? Set it on the process and gate the suite:
  ```bash
  TZ=America/New_York npx vitest run src/…/foo.test.ts
  ```
  ```ts
  describeInTz("America/New_York")("timeline in EST", () => { … });   // skips elsewhere
  ```
- `withTZ(tz, fn)` **throws** when it cannot really apply the zone, rather than silently running in
  `SUITE_TZ`.

The container default is UTC.

---

## 7. Fakes

| Need | Import |
|---|---|
| `window.location` (jsdom throws on navigation) | `stubLocation()` from `@/test/fakes/browser` |
| OAuth popup | `stubWindowOpen()`, `postCallbackMessage(type, data)` |
| `form.submit()` (the OAuth form launch) | `stubFormSubmit()` → `submitted[]` of `{ action, method, fields, connected }` |
| Clipboard | `stubClipboard()`, `removeClipboard()` (forces the `execCommand` fallback) |
| Drivable observers | `installControllableObservers()`, `controllableIntersectionObserver()`, `installFakeRaf()` |
| Scroll container without layout | `makeScrollEl({ scrollHeight, clientHeight })` |
| `File` with a fake size | `makeFile`, `pngFile`, `gifFile`, `movFileNoType`, `bigVideoFile`, `hugeVideoFile`, `pdfFile` from `@/test/fakes/files` |
| `createImageBitmap` / `OffscreenCanvas` | `installCanvasFakes()`, `mockProcessImage()` from `@/test/fakes/canvas` |
| Upload progress (XHR, invisible to MSW) | `installFakeXhr()` from `@/test/fakes/xhr` |
| Hostile localStorage | `failingLocalStorage(mode)`, `seedStorage`, `readStorage` from `@/test/fakes/storage` |
| `sonner` toasts | `sonnerMock()`, `makeToastSpy()`, `fireToastAction(spy)` from `@/test/fakes/toast` |
| product analytics telemetry | `recordingAnalytics()`, `analyticsMock()` from `@/test/fakes/telemetry` |
| Externally-resolved promise | `deferred()`, `deferredQueue()` from `@/test/support/deferred` |
| Hidden / visible tab | `setHidden(bool)`, `fireVisibilityChange()`, `goHidden()`, `goVisible()` + `afterEach(restoreVisibility)` from `@/test/support/visibility` |
| Scoped env vars | `withEnv({ NODE_ENV: "production" }, fn)` from `@/test/support/env` |

Everything from `fakes/browser` restores itself in `afterEach`. The rest returns a `restore()`.

`sonner` is both callable and namespaced (`toast("…")` **and** `toast.error("…")`) — use
`sonnerMock()`, a plain object mock breaks the first form.

---

## 8. FE/BE parity — never hardcode a backend value

```ts
import { describeCrossStack, readContract, readBackendSource, pyIntConst } from "@/test/support/backend";

describeCrossStack("char limits", () => {
  it("matches the backend", () => {
    const src = readBackendSource("app/api/routes/publish_tasks.py");
    expect(postCharHardLimit("threads")).toBe(pyIntConst(src, "THREADS_MAX_CHARS"));
  });
});
```

Contracts available in `back/contracts/`: `limit_error_codes`, `status_enums`,
`notification_types`, `analytics_events`, `networks`.
Prefer `readContract` over parsing Python. Extractors: `pyStringSet`, `pyIntConst`,
`pyLiteralUnion`, `pyIntMap`, `tsUnion`.

Cross-stack suites read `back/` beside `front/`. Always wrap them in `describeCrossStack`, so a
run without `back/` reports them skipped, not red.

---

## 9. House rules

- Assert on user-visible behaviour, never on implementation.
- Prefer testing pure logic extracted from a component over a deep render.
- A test must be green **and** go red when the behaviour breaks. Verify by breaking the line.
- Test names say **why** the case matters, not what the code does.
- react-intl: assert on message ids or rendered output, never on an English string copied into the
  test — unless the test IS the i18n contract.
- Server components (`async function Page()`) cannot be unit-tested. Push logic into `src/lib/*` and
  client components and test those.

## 10. This directory's own tests

`factories.test.ts`, `msw.test.ts`, `render.test.tsx`, `support.test.ts` guard the foundation
itself — the wire timestamp format, the intl throw-on-missing-key, MSW override precedence and
recorder teardown, the fake restore paths. If you change something here, run them.
