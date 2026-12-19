import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import tsconfigPaths from "vite-tsconfig-paths";
import { defineConfig } from "vitest/config";

// `.mts`, not `.ts`: package.json has no `"type": "module"`, so Vite loads a `.ts`
// config through require() and @vitejs/plugin-react v5 is ESM-only (ERR_REQUIRE_ESM).
const ROOT = fileURLToPath(new URL(".", import.meta.url));

// The live front container mounts `front/` at /app, beside next-server under one memory cap: vitest
// there got `next dev` OOM-killed for every session. the test container mounts the
// checkout elsewhere, in a container with its own cap; CI and the host have their own paths.
if (ROOT === "/app/") {
  throw new Error(
    "Front tests never run inside the live front container. From the checkout root: " +
      "make test-front ARGS=<path under front/, e.g. src/lib/urls.test.ts>",
  );
}

// When the Docker VM itself runs out of memory (no container at its cap), the kernel kills the process
// with the largest score: a test run raises its own, so it goes before the live dev servers.
const OOM_SCORE_ADJ = "/proc/self/oom_score_adj";
if (existsSync(OOM_SCORE_ADJ) && Number(readFileSync(OOM_SCORE_ADJ, "utf8")) < 500) {
  writeFileSync(OOM_SCORE_ADJ, "500");
}

/**
 * Files that run in the `node` project instead of `jsdom`.
 *
 * jsdom is built once PER FILE, and it is not cheap: a probe of 24 files
 * containing only `expect(1+1).toBe(2)` spent 383 s of thread time in
 * `environment` under jsdom versus 226 ms under node. Every file listed here was
 * verified to pass in the node environment — if one starts needing the DOM it
 * fails immediately with `window is not defined`, and the fix is to delete its
 * line from this list.
 *
 * The list is explicit rather than a glob on purpose: a NEW test file defaults to
 * jsdom, which is always correct, just slower. Opting in is a deliberate act.
 */
const NODE_PROJECT_FILES = [
  "src/app/\\[lang\\]/(protected)/calendar/_lib/buildMoveTaskPatch.test.ts",
  "src/app/\\[lang\\]/(protected)/calendar/_lib/calendarViews.test.ts",
  "src/app/\\[lang\\]/(protected)/calendar/_lib/types.test.ts",
  "src/app/oauthLandingCaptures.test.ts",
  "src/components/calendar/PeriodPicker.test.ts",
  "src/components/calendar/dndPayload.test.ts",
  "src/components/calendar/planListGrouping.test.ts",
  "src/components/calendar/timeFormat.test.ts",
  "src/components/calendar/timelineGroups.test.ts",
  "src/components/calendar/upcomingHelpers.test.ts",
  "src/components/post/postMediaCompatibility.test.ts",
  "src/components/post/postVariantState.test.ts",
  "src/components/post/scheduleAccountAvailability.test.ts",
  "src/components/post/scheduleComposerState.test.ts",
  "src/components/post/scheduleTime.test.ts",
  "src/components/profile-audit/sections/engagementHealth.test.ts",
  "src/config/profileAuditPlatforms.test.ts",
  "src/lib/dateFormat.test.ts",
  "src/lib/engineVersion.test.ts",
  "src/lib/postStatusStyle.test.ts",
  "src/lib/profile-audit/follow-ratio.test.ts",
  "src/lib/reportClientError.test.ts",
  "src/lib/scrubSensitiveUrl.test.ts",
  "src/lib/serverApiFetch.test.ts",
  "src/lib/to-absolute-url.test.ts",
  "src/lib/urls.test.ts",
  "src/lib/utils.test.ts",
  "src/lib/validations/auth.test.ts",
  "src/lib/xLinks.test.ts",
  "src/services/openapi.integration.test.ts",
  "src/test/config/devMediaImages.test.ts",
  "src/test/config/jsxEntityGlue.test.ts",
  "src/test/config/tailwindPublicSources.test.ts",
  "cloud/test/copy/pricing-copy.test.ts",
  "cloud/test/seo/probe.test.ts",
  "cloud/test/seo/rawHtmlH1.test.ts",
  "cloud/test/seo/route-contract.test.ts",
  "cloud/test/seo/shareCards.test.ts",
  "src/utils/concurrency.test.ts",
  "src/utils/referenceIcons.test.ts",
  "src/utils/relativeTime.test.ts",
];

// Settings both projects share. One object so the two halves cannot drift apart.
const shared = {
  globals: true,                       // describe/it/expect without imports
  clearMocks: true,
  restoreMocks: true,
  mockReset: true,
  css: false,                          // Tailwind classes are opaque strings in tests
  pool: "threads" as const,
  // Node 25+ ships its own `localStorage`, which shadows jsdom's and is undefined
  // without --localstorage-file, so setup.ts's cleanup throws on every test.
  // Switch it off in the workers; a Node without the flag is left alone.
  execArgv: process.allowedNodeEnvironmentFlags.has("--no-experimental-webstorage")
    ? ["--no-experimental-webstorage"]
    : [],
  exclude: ["node_modules", ".next", "e2e/**"],
  // Pin the API base for the whole suite. Dev sets NEXT_PUBLIC_API_URL="/" so
  // the browser calls the API same-origin (next.config proxies it, which is what
  // lets OAuth callbacks work over the HTTPS tunnel) — but that value leaks into
  // the test process from the container env, and a relative base is meaningless
  // in the `node` project, which has no document to resolve it against. Both
  // `services/api.ts` and `test/msw/base.ts` read this var, so pinning it here
  // keeps the client and the MSW handlers on one absolute origin.
  env: { NEXT_PUBLIC_API_URL: "http://localhost:5551" },
};

export default defineConfig({
  plugins: [tsconfigPaths(), react()],
  // An inline PostCSS config, so Vite never loads postcss.config.mjs: its plugin
  // array holds a string for Turbopack, which Vite rejects, and the
  // tests compile no CSS (`css: false`).
  css: { postcss: { plugins: [] } },
  resolve: {
    alias: {
      // Next's compiler makes this module; a test renders the default language.
      "next/root-params": path.resolve(ROOT, "src/test/stubs/next-root-params.ts"),
      "next/image": path.resolve(ROOT, "src/test/stubs/next-image.tsx"),
      "server-only": path.resolve(ROOT, "src/test/stubs/empty.ts"),
    },
  },
  test: {
    // One worker unless the CLI asks for more (`--maxWorkers=N`; the test container passes its own number):
    // vitest's default of CPUs-1 threads in one process reached 2.6 GiB anon on 14 CPUs,
    // too much for a direct host run or a small CI box.
    // Set only when the CLI names none: the projects below inherit it (`extends: true`) and a
    // project's value beats the CLI's root one, so a fixed 1 here silently ignored --maxWorkers.
    maxWorkers: process.argv.some((a) => a.startsWith("--maxWorkers")) ? undefined : 1,
    projects: [
      {
        extends: true,
        test: {
          ...shared,
          name: "node",
          environment: "node",
          setupFiles: ["./src/test/setup.node.ts"],
          include: NODE_PROJECT_FILES,
          // Safe HERE and only here. `isolate: false` reuses one worker context
          // across files; that is exactly what makes it unusable for the
          // component suite (measured: 563 failures with it on globally, because
          // the shared module registry defeats setup.ts's vi.mock calls). These
          // files have no DOM and no Testing Library state, and the one piece of
          // cross-file state they do share — MSW — is reset in afterEach.
          isolate: false,
          testTimeout: 5000,
        },
      },
      {
        extends: true,
        test: {
          ...shared,
          name: "jsdom",
          environment: "jsdom",
          setupFiles: ["./src/test/setup.ts"],
          include: ["{src,cloud}/**/*.{test,spec}.{ts,tsx}"],
          exclude: [...shared.exclude, ...NODE_PROJECT_FILES],
          // Component suites drive dozens of real userEvent interactions against
          // a real jsdom, and under full parallelism the slowest of them blew the
          // 5 s default: 27 of 35 failures on a clean checkout were literally
          // "Test timed out in 5000ms". 30 s:
          // at a load average near 60 (other sessions' suites and Docker beside
          // this one) whole Studio integration tests ran past 15 s; a real hang
          // still fails, only later.
          testTimeout: 30_000,
        },
      },
    ],
    coverage: {
      provider: "v8",
      reporter: ["text-summary", "lcov"],
      reportsDirectory: "./coverage",
      include: ["{src,cloud}/**/*.{ts,tsx}"],
      exclude: [
        "{src,cloud}/**/*.test.{ts,tsx}",
        "{src,cloud}/test/**",
        "src/types/**",
        "src/locales/**",
        "src/app/**/layout.tsx",
        "src/app/**/page.tsx",           // server components — see below
        "src/app/**/{sitemap,robots,opengraph-image}.ts",
        "src/components/ui/**",          // shadcn primitives, vendored not authored
      ],
      thresholds: { lines: 55, functions: 55, branches: 45, statements: 55 },
    },
  },
});
