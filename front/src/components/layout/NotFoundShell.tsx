"use client";

import * as React from "react";
import { IntlContext } from "react-intl";

import { MainLayout } from "@/components/layout/MainLayout";
// Outside the root layout its stylesheets are gone too: the fallback brings
// the theme tokens and the framed chassis itself (globals.css holds both, as
// for global-error).
import "@/app/globals.css";

/**
 * The root 404's shell. Normally `app/not-found.tsx` renders inside the root
 * layout and gets the full site chrome (MainLayout: Header and Footer, which
 * need its providers — react-intl, theme, auth).
 *
 * Next also renders the root `not-found` *without* the root layout: a server
 * action answering not-found (an unknown Next-Action id, an action calling
 * `notFound()`) goes through `createNotFoundLoaderTree`, which keeps no layout.
 * There MainLayout's `useIntl()` threw and the 404 became a 500.
 * So when the root layout's IntlProvider is absent, the page renders
 * as its own document on the same chassis, without the provider-bound chrome.
 */
export function NotFoundShell({ children }: { children: React.ReactNode }) {
  const intl = React.useContext(IntlContext);
  if (intl) return <MainLayout>{children}</MainLayout>;
  return (
    <html lang="en">
      <body className="antialiased">
        <div className="pf-site">
          <div className="pf-frame flex min-h-screen flex-col">
            <main className="flex flex-1 flex-col">{children}</main>
          </div>
        </div>
      </body>
    </html>
  );
}
