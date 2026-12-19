/**
 * The root layout's provider order, read from its source.
 *
 * Providers mount UI of their own — `BillingLimitProvider` renders the
 * buy-credits dialog, which calls `useIntl()`. With `IntlProvider` nested
 * below them, that dialog threw "Could not find required intl object" and took
 * the whole app down for every account that opened it. Component tests cannot see this: every test render
 * supplies its own intl above the tree.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const source = readFileSync(path.join(__dirname, "[lang]/layout.tsx"), "utf8");

const PROVIDERS_THAT_RENDER_UI = [
  "AnalyticsProvider",
  "AuthProvider",
  "PublishTaskProvider",
  "ThemeProvider",
  "TooltipProvider",
  "BillingLimitProvider",
  "XReauthProvider",
  "SocialAccountConflictProvider",
  "CalendarGateProvider",
];

describe("root layout", () => {
  it("opens IntlProvider once, above every provider that renders UI", () => {
    const opens = source.match(/<IntlProvider locale/g) ?? [];
    expect(opens).toHaveLength(1);
    const intlAt = source.indexOf("<IntlProvider locale");
    for (const name of PROVIDERS_THAT_RENDER_UI) {
      const at = source.indexOf(`<${name}>`);
      expect(at, `${name} is mounted in layout.tsx`).toBeGreaterThan(-1);
      expect(intlAt, `IntlProvider must open before ${name}`).toBeLessThan(at);
    }
  });
});
