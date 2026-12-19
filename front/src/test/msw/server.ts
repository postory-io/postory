import { setupServer } from "msw/node";

import { defaultHandlers } from "./handlers";

// `defaultHandlers` is the aggregate declared in ./handlers/index.ts — the real
// per-domain packs (account, billing, posts, calendar, tools, blog). Installing
// it here is what makes every test's happy-path endpoint stubbed by default;
// per-test overrides go through `server.use(...)` and are reset after each test.
export const server = setupServer(...defaultHandlers);
