/**
 * Next renders the root not-found outside the root layout for a
 * server action's not-found; there MainLayout's useIntl() threw and the 404
 * became a 500. The shell keeps the chrome inside the layout and renders its
 * own document without it.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import { NotFoundShell } from "./NotFoundShell";

vi.mock("@/components/layout/MainLayout", () => ({
  MainLayout: ({ children }: { children: React.ReactNode }) => <div data-chrome="main-layout">{children}</div>,
}));

describe("NotFoundShell", () => {
  it("wraps the page in MainLayout under the root layout's IntlProvider", () => {
    const html = renderToStaticMarkup(
      <IntlProvider locale="en" messages={{}}>
        <NotFoundShell>
          <section data-testid="not-found-page" />
        </NotFoundShell>
      </IntlProvider>,
    );
    expect(html).toContain('data-chrome="main-layout"');
    expect(html).toContain('data-testid="not-found-page"');
    expect(html).not.toContain("<html");
  });

  it("renders its own document, without the provider-bound chrome, outside the root layout", () => {
    const html = renderToStaticMarkup(
      <NotFoundShell>
        <section data-testid="not-found-page" />
      </NotFoundShell>,
    );
    expect(html).toContain('<html lang="en">');
    expect(html).toContain('data-testid="not-found-page"');
    expect(html).not.toContain("main-layout");
  });
});
