"use client";

import { ThemeProvider as NextThemesProvider } from "next-themes";

import { clientInertScriptType } from "@/components/BootScript";

/**
 * Light is the site's default, everywhere — marketing, blog, tools and the app.
 *
 * `enableSystem` stays false on purpose: "light by default" means light for every
 * first visit, not "whatever the OS says". The OS preference would make the
 * default unpredictable, which is the one thing a default is for.
 *
 * Anyone who has already chosen a theme keeps it: next-themes reads the stored
 * key before this default applies, so `defaultTheme` only decides for browsers
 * that have never toggled.
 *
 * next-themes renders its pre-paint script inline; `scriptProps` gives it the
 * client-inert type so a client-rendered document (a nested `notFound()`) does
 * not trip React's script-tag warning — see `BootScript`.
 */
export function ThemeProvider({ children }: { children: React.ReactNode }) {
  return (
    <NextThemesProvider
      attribute="class"
      defaultTheme="light"
      enableSystem={false}
      scriptProps={{ type: clientInertScriptType() }}
    >
      {children}
    </NextThemesProvider>
  );
}
