/**
 * The default handler set installed for EVERY test by `setup.ts`.
 *
 * `onUnhandledRequest: "error"` means an endpoint missing from here fails the
 * test naming the URL — which is the desired signal, not a nuisance: it says
 * "this component talks to an API nobody declared". Add the endpoint to the
 * right pack rather than silencing it.
 *
 * Per-test overrides go through `server.use(...)`, which takes precedence and
 * is reset after each test.
 */
export * from "./account";
export * from "@/test/msw/handlers/billing";
export * from "./posts";
export * from "./scheduledPosts";
export * from "./calendar";
export * from "@/test/msw/handlers/blog";
export * from "./showcase";

import { accountHandlers } from "./account";
import { defaultBillingHandlers } from "@/test/msw/handlers/billing";
import { defaultBlogHandlers } from "@/test/msw/handlers/blog";
import { defaultCalendarHandlers } from "./calendar";
import { defaultPostHandlers } from "./posts";
import { defaultScheduledPostHandlers } from "./scheduledPosts";
import { defaultShowcaseHandlers } from "./showcase";

export const defaultHandlers = [
  ...accountHandlers,
  ...defaultBillingHandlers,
  ...defaultPostHandlers,
  ...defaultScheduledPostHandlers,
  ...defaultCalendarHandlers,
  ...defaultBlogHandlers,
  ...defaultShowcaseHandlers,
];
