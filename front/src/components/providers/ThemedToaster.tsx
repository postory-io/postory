"use client";

import { useIntl } from "react-intl";
import { useTheme } from "next-themes";
import { Toaster } from "sonner";


/**
 * The app's one `<Toaster>`, themed from next-themes (the app's
 * `ThemeProvider`) so a toast in dark mode is not a bright white box. Light is
 * sonner's own default, so light mode is unchanged; before next-themes resolves
 * (server render, first paint) it stays light, the app's default too. Its region
 * label ("Notifications alt+T") is sonner's English unless given one: ours is in
 * the page's language, English on an English page under a uk app.
 */
export function ThemedToaster() {
  const { resolvedTheme } = useTheme();
  const intl = useIntl();
  return (
    <Toaster
      position="bottom-center"
      // Above a docked chat composer (useToastReserve), never over its quick actions.
      offset={{ bottom: "calc(24px + var(--toast-reserve, 0px))" }}
      mobileOffset={{ bottom: "calc(16px + var(--toast-reserve, 0px))" }}
      theme={resolvedTheme === "dark" ? "dark" : "light"}
      containerAriaLabel={intl.formatMessage({ id: "notifications.title", defaultMessage: "Notifications" })}
    />
  );
}
