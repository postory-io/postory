"use client";

import type { ReactNode } from "react";
import Link from "@/components/i18n/SiteLink";
import { useIntl } from "react-intl";

import { LanguageSwitcher } from "@/components/i18n/LanguageSwitcher";
import { Logo } from "@/components/Logo";
import { AuthShowcase } from "@/components/auth/AuthShowcase";
import { OwnServerShowcase } from "@/components/auth/OwnServerShowcase";
import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { PUBLIC_SITE } from "@/edition/publicRoots";
import "@/components/auth/auth-frame.css";

/**
 * The sign-in pages' frame: the bar with the logo and the way back, the showcase (lg and up), the form column.
 * `loading`: no showcase yet, so it never flashes at a signed-in visitor on the way to the app.
 * The showcase is the cloud's creators' wall where a public site stands before it, else the own
 * server's (`OwnServerShowcase`, its product loop `loop` read by the server layout).
 */
export function AuthFrame({
  addAccount = false,
  loading = false,
  loop,
  children,
}: {
  addAccount?: boolean;
  loading?: boolean;
  loop?: LoopMedia;
  children?: ReactNode;
}) {
  const intl = useIntl();
  return (
    // data-cookie-reserve: the form column reserves the cookie banner's strip
    // itself (`.pa-main`); body padding would add a band under the showcase.
    <div className="pa-auth" data-cookie-reserve>
      {/* The site header's place: the logo at the page's top-left, as on the
          public pages (Header.tsx), and the way back on the right. */}
      <header className="pa-head">
        <div className="pa-head-in">
          <Link href="/" className="-my-2 flex items-center gap-2 py-2">
            <Logo className="text-foreground" />
          </Link>
          <div className="flex items-center gap-2">
            <LanguageSwitcher />
          {/* With no site before the sign-in page there is no home to go back to. */}
          {(addAccount || PUBLIC_SITE) && <Link href={addAccount ? "/app" : "/"} className="pa-back">
            {addAccount
              ? intl.formatMessage({
                  id: "auth.layout.back_to_app",
                  defaultMessage: "Back to app",
                })
              : intl.formatMessage({
                  id: "auth.layout.back_to_home",
                  defaultMessage: "Back to home",
                })}
          </Link>}
          </div>
        </div>
      </header>

      <div className="pa-grid">
        {/* Left - the showcase (lg and up) */}
        {loading ? <aside className="pa-show" aria-hidden /> : PUBLIC_SITE ? <AuthShowcase /> : <OwnServerShowcase loop={loop} />}

        {/* Right - the form column */}
        <main className="pa-main">
          <div className="pa-slot pa-cards">{loading ? <AuthLoading /> : children}</div>
        </main>
      </div>
    </div>
  );
}

/**
 * The form's place until it can be drawn. It is in the page's HTML: the form itself
 * waits for the page's scripts, 6-8 s on a slow phone, and an empty page there read as broken.
 */
export function AuthLoading() {
  const intl = useIntl();
  return (
    <section className="pa-panel" role="status" data-testid="auth-loading">
      <div className="flex min-h-[360px] flex-col items-center justify-center gap-4 p-9 text-dim">
        <span aria-hidden className="size-7 animate-spin rounded-full border-2 border-spot-text border-t-transparent" />
        {intl.formatMessage({ id: "auth.loading", defaultMessage: "Loading..." })}
      </div>
    </section>
  );
}
