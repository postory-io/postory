import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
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
 * Files that run in node instead of jsdom, which is built once PER FILE and is not cheap: 24 files holding only
 * `expect(1+1).toBe(2)` spent 383 s of thread time building jsdom, 226 ms under node.
 *
 * A `.test.ts` that names nothing of the DOM goes there by itself (a list kept by hand held 41 of 250). One whose
 * SOURCE needs the DOM fails there (`window is not defined`, an empty upload): add it to NEEDS_DOM.
 *
 * `shared`: one worker context for all of them (`isolate: false`). A file that mocks modules or replaces globals
 * keeps a context of its own: with a shared module registry another file's import defeats its mock.
 */
const NAMES_THE_DOM = /render\(|renderHook|\bdocument\b|\bwindow\b|localStorage|sessionStorage|screen\.|jsdom|navigator/;
const OWN_CONTEXT = /vi\.(mock|doMock|resetModules|stubGlobal|stubEnv|useFakeTimers)\b/;
const NEEDS_DOM = [
  "cloud/lib/signupWelcome.test.ts",
  "src/components/media/referenceVideos.test.ts",
  "src/services/mediaLibrary.parts.test.ts",
  "src/services/uploads.test.ts",
];

const nodeFiles = { shared: [] as string[], own: [] as string[] };
for (const top of ["src", "cloud"]) {
  if (!existsSync(path.join(ROOT, top))) continue;
  for (const name of readdirSync(path.join(ROOT, top), { recursive: true, encoding: "utf8" })) {
    const file = `${top}/${name}`;
    if (!name.endsWith(".test.ts") || NEEDS_DOM.includes(file)) continue;
    const text = readFileSync(path.join(ROOT, file), "utf8");
    if (NAMES_THE_DOM.test(text)) continue;
    nodeFiles[OWN_CONTEXT.test(text) ? "own" : "shared"].push(file.replace(/[\\[\]()]/g, "\\$&"));
  }
}

// Settings the projects share. One object so they cannot drift apart.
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
  exclude: ["node_modules", ".next"],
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
      ...(["shared", "own"] as const).map((context) => ({
        extends: true as const,
        test: {
          ...shared,
          name: context === "shared" ? "node" : "node-own",
          environment: "node" as const,
          setupFiles: ["./src/test/setup.node.ts"],
          include: nodeFiles[context],
          isolate: context === "own",
          testTimeout: 10_000,
        },
      })),
      {
        extends: true,
        test: {
          ...shared,
          name: "jsdom",
          environment: "jsdom",
          setupFiles: ["./src/test/setup.ts"],
          include: ["{src,cloud}/**/*.{test,spec}.{ts,tsx}"],
          exclude: [...shared.exclude, ...nodeFiles.shared, ...nodeFiles.own],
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
