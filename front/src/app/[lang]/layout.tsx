import type { Metadata, Viewport } from "next";
import "../globals.css";
import { IntlProvider } from "@/components/IntlProvider";
import { AuthProvider } from "@/components/providers/AuthProvider";
import { ReferenceDataProvider } from "@/contexts/ReferenceDataContext";
import { ErrorReporter } from "@/components/ErrorReporter";
import { PublishTaskProvider } from "@/components/PublishTaskProvider";
import { ProcessingSessionProvider } from "@/contexts/ProcessingSessionContext";
import { ThemeProvider } from "@/components/providers/ThemeProvider";
import palette from "@/lib/theme/palette.json";
import { ThemedToaster } from "@/components/providers/ThemedToaster";
import { AccountDeletedNotice } from "@/components/providers/AccountDeletedNotice";
import { AnalyticsProvider } from "@/components/providers/AnalyticsProvider";
import { MotionProvider } from "@/components/providers/MotionProvider";
import { TooltipProvider } from "@/components/ui/tooltip";
import { BillingLimitProvider } from "@/components/billing/BillingLimitProvider";
import { XReauthProvider } from "@/components/connectors/XReauthProvider";
import { SocialAccountConflictProvider } from "@/components/connectors/SocialAccountConflictProvider";
import { CalendarGateProvider } from "@/contexts/CalendarGateContext";
import { PageDepthBeacon } from "@/components/ab/PageDepthBeacon";
import { SubscriptionLoginHost } from "@/components/localAi/SubscriptionLoginHost";
import { ReconnectHost } from "@/components/connectors/ReconnectHost";
import { BootScript } from "@/components/BootScript";
import { XSignInReturnRedirect } from "@/components/auth/XSignInReturnRedirect";
import { PlanCheckoutCancelWatch } from "@/components/billing/plans/PlanCheckoutCancelWatch";
import { OpenSourceAnnouncement } from "@/components/promo/OpenSourceAnnouncement";
import { CAPTURE_BOOT_SCRIPT } from "@/components/start/capture/captureStash";
import { TRANSLATED_DOM_GUARD_SCRIPT } from "@/lib/translatedDomGuard";
import { preload } from "react-dom";
import { notFound } from "next/navigation";
import { isLocale, localeDir, LOCALES } from "@/lib/i18n/config";
import { LOCALE_BOOT_SCRIPT } from "@/lib/i18n/localeBootScript";
import { metadataIn } from "@/lib/i18n/metadata";
import { siteLocale } from "@/lib/i18n/server";
import { siteMetadata } from "@/edition/siteMetadata";
import { RuntimeConfigScript } from "@/edition/RuntimeConfigScript";

/*
 * The latin file of each layout face, preloaded: self-hosted in
 * public/fonts/ under a content hash, declared in fonts/fonts.css (which
 * globals.css imports) with the family names and --font-* variables
 * next/font/local gave them. Plain files rather than next/font:
 * next/font's CSS was a render-blocking stylesheet of its own on every page.
 * A renamed file changes here and in fonts.css together. Preloaded through
 * ReactDOM.preload, not a <link> in <head>: React emits a rendered preload
 * link as a resource hint as well, so each face was in the served head twice.
 */
const PRELOADED_FONTS = [
  "/fonts/inter-latin.c9407645.woff2",
  "/fonts/manrope-latin.8bd97e6b.woff2",
  "/fonts/geist-mono-latin.5f3d6ad6.woff2",
  "/fonts/playfair-display-latin.5d91eb5d.woff2",
];

/**
 * The browser chrome takes the page's own background — `--background` in
 * globals.css, through the generated palette (a meta tag cannot read CSS). It
 * follows the OS scheme: a user who picked the other theme in-app gets the
 * OS's colour here.
 */
export const viewport: Viewport = {
  // Android shrinks the page with its keyboard, so what stands at the foot stays in sight (iOS: useKeyboardInset).
  interactiveWidget: "resizes-content",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: palette.light.background },
    { media: "(prefers-color-scheme: dark)", color: palette.dark.background },
  ],
};

/** Every page's head until it says its own; the home's links to its other languages are the home's alone. */
export async function generateMetadata(): Promise<Metadata> {
  const inherited = await metadataIn(siteMetadata, await siteLocale());
  return { ...inherited, alternates: { canonical: inherited.alternates?.canonical } };
}

/** Every page is built once per language (lib/i18n/config.ts says which one a visitor gets). */
export function generateStaticParams() {
  return LOCALES.map((lang) => ({ lang }));
}

export default async function RootLayout({ children, params }: LayoutProps<"/[lang]">) {
  const { lang } = await params;
  if (!isLocale(lang)) notFound();
  for (const href of PRELOADED_FONTS) preload(href, { as: "font", type: "font/woff2", crossOrigin: "" });
  return (
    <html lang={lang} dir={localeDir(lang)} suppressHydrationWarning>
      <head>
        {/* An own server's address and sign-in apps, before any script reads them (edition/runtimeConfig.ts). */}
        <RuntimeConfigScript />
        {/* First of all: the reader's language, before anything is drawn or measured. */}
        <BootScript code={LOCALE_BOOT_SCRIPT} />
        {/*
          Pre-init error buffer. Runs synchronously before any other JS so that
          errors thrown during initial parse/hydration — i.e. before product analytics'
          requestIdleCallback init fires — are still captured. Drained in
          AnalyticsProvider.tsx after analytics.init() completes. Hard-capped at
          20 entries so a runaway loop or a never-loading product analytics can't grow
          the buffer unbounded.
        */}
        <BootScript
          code={`(function(){var b=[];window.__phErrBuf=b;function p(e){if(window.__phErrBuf&&window.__phErrBuf.length<20)window.__phErrBuf.push(e);}window.addEventListener('error',p);window.addEventListener('unhandledrejection',p);})();`}
        />
        {/*
          "Share to Postory" from Chrome: a capture in /app's fragment moves to
          this tab's storage and out of the URL before Next or product analytics read it
          (captureStash.ts).
        */}
        <BootScript code={CAPTURE_BOOT_SCRIPT} />
        {/* A page the browser translates keeps working: no crash, no lost price (its comment says how). */}
        <BootScript code={TRANSLATED_DOM_GUARD_SCRIPT} />
      </head>
      <body
        className="antialiased"
      >
        <ErrorReporter>
          {/* Above every provider that renders UI: BillingLimitProvider mounts
              BuyCreditsDialog (react-intl), and a provider below this line may
              use `useIntl()`. */}
          <IntlProvider locale={lang}>
          {/* Outermost of the UI providers so every framer-motion component in
              the tree inherits it — see MotionProvider for why. */}
          <MotionProvider>
          <AnalyticsProvider>
            <AuthProvider>
              <ReferenceDataProvider>
                <PublishTaskProvider>
                  <ProcessingSessionProvider>
                    <ThemeProvider>
                      <TooltipProvider>
                        {/* Surfaces the upgrade dialog automatically on any
                            429/403 plan-limit / feature-locked API error,
                            app-wide, with no per-call-site wiring. */}
                        <BillingLimitProvider>
                          {/* Opens the "reconnect your X account" modal app-wide
                              whenever any action hits a legacy OAuth 1.0a X
                              connection blocked by the OAuth 2.0 migration (409
                              x_reauth_required), with no per-call-site wiring. */}
                          <XReauthProvider>
                            <SocialAccountConflictProvider>
                              {/* Read-only gate for the content calendar: derives
                                  `locked` from /api/usage/me and lets any calendar
                                  write surface (incl. the top-bar timer/pause
                                  controls rendered across multiple layouts) open
                                  the upgrade dialog. Mounted app-wide, fetches only
                                  when authenticated. */}
                              <CalendarGateProvider>
                                {children}
                              </CalendarGateProvider>
                            </SocialAccountConflictProvider>
                          </XReauthProvider>
                        </BillingLimitProvider>
                        <ThemedToaster />
                        {/* Local installs only: the sign-in a "Log in" control opens. */}
                        <SubscriptionLoginHost />
                        {/* Every Reconnect, from any surface: the account's connect flow in place. */}
                        <ReconnectHost />
                        {/* After the Toaster, so it is subscribed when the
                            self-delete landing's "Account deleted." fires. */}
                        <AccountDeletedNotice />
                        {/* Counts distinct pages per session so an experiment
                            can tell "the headline sent them into the site" from
                            "the headline emptied it". Renders nothing, and does
                            nothing at all for a visitor with no A/B cookie —
                            which is every visitor who has not landed on a page
                            that runs an experiment. */}
                        <PageDepthBeacon />
                        {/* A Back from x.com that missed /register: back to its return help. */}
                        <XSignInReturnRedirect />
                        {/* Back from a plan's checkout page unpaid (`?checkout=cancel`), on any page. */}
                        <PlanCheckoutCancelWatch />
                        {/* "Postory is now open source", 10 s after landing, until closed once (cloud only). */}
                        <OpenSourceAnnouncement />
                      </TooltipProvider>
                    </ThemeProvider>
                  </ProcessingSessionProvider>
                </PublishTaskProvider>
              </ReferenceDataProvider>
            </AuthProvider>
          </AnalyticsProvider>
          </MotionProvider>
          </IntlProvider>
        </ErrorReporter>
      </body>
    </html>
  );
}
