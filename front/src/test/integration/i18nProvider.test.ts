/**
 * `components/IntlProvider.tsx` — the app's real provider, its error policy.
 * Which language a page gets is `IntlProvider.test.tsx`'s and the language-choice
 * tests'; here only what the provider does with a message it cannot format.
 *
 * `renderWithProviders` builds its OWN react-intl provider with a throwing
 * `onError`, so nothing in the suite reaches this branch except these tests.
 *
 * `.ts`, so the tree is built with `createElement` rather than JSX.
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { createElement, Suspense } from "react";
import { FormattedMessage } from "react-intl";
import { beforeAll, describe, expect, it } from "vitest";

import { IntlProvider } from "@/components/IntlProvider";
import { setPathname } from "@/test/setup";

/**
 * The first React render in a file pays once for jsdom, react-dom and the Intl
 * caches — seconds inside the container. Spend it in a hook so it is not charged
 * to whichever test happens to run first.
 */
beforeAll(() => {
  render(createElement("div", null, "warm-up"));
  cleanup();
}, 60_000);

describe("the provider's own error policy", () => {
  it("keeps rendering when the active language has no translation for an id", async () => {
    setPathname("/calendar");
    const tree = createElement(
      Suspense,
      { fallback: null },
      // IntlProvider's props type requires children, so they go as a prop here.
      // eslint-disable-next-line react/no-children-prop
      createElement(
        IntlProvider,
        {
          locale: "de",
          // A synthetic id, in no catalogue: the MISSING_TRANSLATION path.
          children: createElement(
            "span",
            { "data-testid": "untranslated" },
            createElement(FormattedMessage, {
              id: "test.i18n_provider.untranslated_probe",
              defaultMessage: "Plan paused",
            }),
          ),
        },
      ),
    );

    await act(async () => {
      expect(() => render(tree)).not.toThrow();
    });
    expect(await screen.findByTestId("untranslated")).toHaveTextContent("Plan paused");
  });

  // I7, against the provider the app actually ships.
  it("lets a formatting error escape render instead of degrading silently", () => {
    const missingValues = createElement(
      IntlProvider,
      null,
      createElement(FormattedMessage, {
        id: "notifications.selectedCount",
        defaultMessage: "{count} selected",
      }),
    );

    expect(() => render(missingValues)).toThrow(/FORMAT_ERROR/);
  });
});
