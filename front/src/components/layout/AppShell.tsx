"use client";

import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { usePathname } from "@/lib/i18n/usePathname";
import { FormattedMessage, useIntl } from "react-intl";

import { BannedPage } from "@/components/BannedPage";
import { BillingStatusBanners } from "@/components/billing/BillingStatusBanners";
import { useAccountLanguage } from "@/components/i18n/useAccountLanguage";
import { AppSidebar } from "@/components/layout/AppSidebar";
import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail";
import { TOP_BAR_HEIGHT_CLASS, TopBarProvider } from "@/components/layout/topbar/TopBarContext";
import { TopBarFrame } from "@/components/layout/topbar/TopBarFrame";
import { useEdgeScroll } from "@/components/layout/useEdgeScroll";
import { useKeyboardInset } from "@/components/layout/useKeyboardInset";
import { MovedPagesProvider, movedPageExit } from "@/components/layout/movedPages";
import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext";
import { useAuth } from "@/hooks/useAuth";
import { useSidebarState } from "@/hooks/useSidebarState";
import { useSignupWelcomeGate } from "@/hooks/useSignupWelcomeGate";
import { cn } from "@/lib/utils";

interface AppShellProps {
  children: React.ReactNode;
  /** A banned/suspended account sees the ban notice instead of the app (off for settings, as before). */
  bannedGate?: boolean;
  /** The agent's routes (`/app`, `/studio/*`): `<main>` does not scroll, their pages scroll themselves. */
  fullBleed?: boolean;
  /** The chassis' faint grid behind the page; off where a page draws its own rules (the calendar). */
  groundGrid?: boolean;
  /** From md the card has no top bar (the chat session: its own header row is the card's top); phones keep it for the menu. */
  topBarPhoneOnly?: boolean;
  /** The billing banner stays above the page, under the bar: the calendar opens scrolled to its hour, past a banner that scrolls with it. */
  bannerPinned?: boolean;
}

/**
 * /login for a signed-out visitor, carrying the page they asked for as `next`
 * (LoginForm honours it through useSafeNextPath), so an email or bookmark deep
 * link lands back on its page after sign-in. Bare /login from / and /app.
 */
export function loginHref(here: string): string {
  if (here === "/" || here === "/app") return "/login";
  return `/login?next=${encodeURIComponent(here)}`;
}

/**
 * The single signed-in app shell: auth gate, sidebar, top bar, billing banners
 * and `<main>`. The route-group layout clients are thin
 * wrappers that pick its props.
 */
export function AppShell({
  children,
  bannedGate = true,
  fullBleed = false,
  groundGrid = true,
  topBarPhoneOnly = false,
  bannerPinned = false,
}: AppShellProps) {
  const { isAuthenticated, isLoading, userStatus } = useAuth();
  const router = useRouter();
  useAccountLanguage();
  const { isMobileOpen, setMobileOpen, toggleMobile } = useSidebarState();
  // Without the banned gate a restricted account reads as signed out (settings, as before).
  const heldForBanNotice = bannedGate && !!userStatus;

  useEffect(() => {
    if (!isLoading && !isAuthenticated && !heldForBanNotice) {
      // A page that moved to another product goes there, not to sign in.
      const exit = movedPageExit();
      if (exit) {
        window.location.replace(exit);
        return;
      }
      router.replace(loginHref(window.location.pathname + window.location.search));
    }
  }, [isAuthenticated, isLoading, heldForBanNotice, router]);

  // While the gate sends the tab to /welcome no page mounts: its own effects
  // (Calendar's URL normalising) would undo the redirect.
  const toWelcome = useSignupWelcomeGate();

  if (isLoading || toWelcome) {
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <div className="flex flex-col items-center gap-4">
          <div className="size-8 animate-spin rounded-full border-4 border-muted border-t-primary" />
          <p className="text-sm text-muted-foreground">
            <FormattedMessage id="common.loading" defaultMessage="Loading..." />
          </p>
        </div>
      </div>
    );
  }

  if (heldForBanNotice && userStatus) {
    return <BannedPage statusInfo={userStatus} />;
  }

  if (!isAuthenticated) {
    return null;
  }

  return (
    <MobileSidebarProvider toggleMobile={toggleMobile}>
      <TopBarProvider>
        <MovedPagesProvider>
          <ShellFrame
            fullBleed={fullBleed}
            groundGrid={groundGrid}
            topBarPhoneOnly={topBarPhoneOnly}
            bannerPinned={bannerPinned}
            sidebar={
              <AppSidebar
                isMobileOpen={isMobileOpen}
                onMobileClose={() => setMobileOpen(false)}
              />
            }
          >
            {children}
          </ShellFrame>
        </MovedPagesProvider>
      </TopBarProvider>
    </MobileSidebarProvider>
  );
}

/** `<main>`'s id — the skip link's target. */
export const MAIN_CONTENT_ID = "main-content";

interface ShellFrameProps {
  children: React.ReactNode;
  fullBleed: boolean;
  groundGrid: boolean;
  topBarPhoneOnly: boolean;
  bannerPinned: boolean;
  sidebar: React.ReactNode;
}

/**
 * The root carries `--app-topbar-h`. The layout:
 * the rail on the left is the menu alone;
 * right of it one rounded card, whose top is the one bar every page shares
 * (`TopBarFrame`) and whose body is `<main>`. The root never scrolls: `<main>`
 * does, at every width — or, on the agent's routes (`fullBleed`), the page
 * inside it. Below md the card has no frame, edge to edge as before. Owns the
 * secondary rail's slot (`SecondaryRail`): the card's body row is
 * `[a page's column | <main>]`, under the bar, so the bar spans the card.
 */
function ShellFrame({ children, fullBleed, groundGrid, topBarPhoneOnly, bannerPinned, sidebar }: ShellFrameProps) {
  const intl = useIntl();
  const { setTarget, api: secondaryRailApi } = useSecondaryRailSlot();
  const mainRef = useScrollTopOnRouteChange();
  const scrollFromEdge = useEdgeScroll(mainRef);
  const shellRef = useRef<HTMLDivElement>(null);
  useKeyboardInset(shellRef);
  // data-cookie-reserve: the shell reserves the cookie banner's strip in its
  // own <main> (globals.css), so the page itself never scrolls.
  return (
    <SecondaryRailProvider value={secondaryRailApi}>
      <div ref={shellRef} data-testid="app-shell" data-cookie-reserve className={cn("h-[var(--app-h,100dvh)] overflow-hidden bg-shell", TOP_BAR_HEIGHT_CLASS)}>
        {/* The first stop for a keyboard: past the sidebar and the top bar, straight to the page. */}
        <a
          href={`#${MAIN_CONTENT_ID}`}
          // `focus:not-sr-only` resets padding to 0, so the chip's padding is set on focus too.
          className="sr-only rounded-xl border border-line2 bg-card text-sm font-medium text-foreground outline-none focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:px-3 focus:py-2 focus-visible:ring-2 focus-visible:ring-ring"
          data-testid="skip-to-content"
        >
          {intl.formatMessage({ id: "app_shell.skip_to_content", defaultMessage: "Skip to main content" })}
        </a>
        {sidebar}
        <div
          data-testid="app-column"
          className="flex h-full min-h-0 flex-col md:ml-[92px] md:py-2 md:pr-2"
          onPointerDown={scrollFromEdge}
        >
          <div
            data-testid="app-card"
            className={cn(
              "relative flex min-h-0 flex-1 flex-col overflow-hidden bg-background md:rounded-[18px] md:border md:border-line2",
              groundGrid && CHASSIS_GRID,
            )}
          >
            <TopBarFrame className={topBarPhoneOnly ? "md:hidden" : undefined} />
            {bannerPinned && <BillingStatusBanners />}
            {/* While a closed panel's toggle floats over the page's corner, the billing bar starts clear of it. */}
            <div className="relative flex min-h-0 flex-1 md:has-[aside[data-state=collapsed],aside[data-state=peek]]:[--billing-bar-inset:56px]">
              {/* A page's own column under the bar (the chat panel), from md; empty, it takes no room. */}
              <div ref={setTarget} data-testid="secondary-rail-slot" className="hidden shrink-0 md:flex" />
              {/* tabIndex -1: the skip link can move focus here; no ring on a whole page. */}
              <main
                ref={mainRef}
                id={MAIN_CONTENT_ID}
                tabIndex={-1}
                className={cn(
                  "flex min-h-0 min-w-0 flex-1 flex-col outline-none pb-[var(--cookie-banner-reserve,0px)]",
                  fullBleed ? "overflow-hidden" : "overflow-y-auto",
                )}
              >
                {/* At the top of the page, and scrolled away with it. */}
                {!bannerPinned && <BillingStatusBanners />}
                {children}
              </main>
            </div>
          </div>
        </div>
      </div>
    </SecondaryRailProvider>
  );
}

/**
 * `<main>` is the page's scroller, so nothing resets it between pages the way
 * a document load resets the window: a new path (not a `#` jump, not a query
 * change) starts at the top.
 */
function useScrollTopOnRouteChange() {
  const mainRef = useRef<HTMLElement>(null);
  const pathname = usePathname();
  const previous = useRef(pathname);
  useEffect(() => {
    if (previous.current === pathname) return;
    previous.current = pathname;
    if (window.location.hash) return;
    mainRef.current?.scrollTo({ top: 0, left: 0, behavior: "auto" });
  }, [pathname]);
  return mainRef;
}

/** A faint aurora glow at the top of the card (globals.css .app-glow), behind the app's pages. */
const CHASSIS_GRID = "app-glow";
