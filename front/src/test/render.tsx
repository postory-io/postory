import { render, type RenderOptions } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { IntlProvider } from "react-intl";

import enMessages from "@/locales/en.json";

/**
 * Wrap in the REAL react-intl provider with the REAL en.json.
 *
 * Deliberately not a stub: a missing translation key is a real user-visible bug
 * (the id renders raw), and this is the only place it gets caught. onError throws
 * so a missing key fails the test — note that app/src IntlProvider only warns.
 */
function Providers({ children }: { children: ReactNode }) {
  return (
    <IntlProvider
      locale="en"
      defaultLocale="en"
      messages={enMessages as Record<string, string>}
      onError={(err) => { throw err; }}
    >
      {children}
    </IntlProvider>
  );
}

/** The same provider as a `wrapper`, for `renderHook` over a hook that calls `useIntl`. */
export { Providers as IntlWrapper };

export function renderWithProviders(ui: ReactElement, options?: Omit<RenderOptions, "wrapper">) {
  return render(ui, { wrapper: Providers, ...options });
}

export * from "@testing-library/react";
export { default as userEvent } from "@testing-library/user-event";
