"use client";

import { useIntl } from "react-intl";
import { useSyncExternalStore } from "react";
import { useTheme } from "next-themes";


const subscribeHydration = () => () => {};
const clientSnapshot = () => true;
const serverSnapshot = () => false;

/** Preserve server placeholders until React switches to the client snapshot. */
export function useHydrated() {
  return useSyncExternalStore(subscribeHydration, clientSnapshot, serverSnapshot);
}

/** Shared control state over ThemeProvider's persisted, light-by-default theme. */
export function useThemeControl() {
  const { resolvedTheme, setTheme } = useTheme();
  const intl = useIntl();
  const mounted = useHydrated();

  const isDark = resolvedTheme === "dark";
  const darkLabel = intl.formatMessage({ id: "sidebar.dark_mode", defaultMessage: "Dark mode" });
  const label = isDark
    ? intl.formatMessage({ id: "sidebar.light_mode", defaultMessage: "Light mode" })
    : darkLabel;

  return { mounted, isDark, label, darkLabel, toggleTheme: () => setTheme(isDark ? "light" : "dark") };
}
