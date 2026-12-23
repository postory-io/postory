"use client";

import { useEffect, useState } from "react";

import { LanguageSwitcher } from "@/components/i18n/LanguageSwitcher";
import { NotificationBell } from "@/components/layout/NotificationBell";
import { OnboardingPopover } from "@/components/onboarding/OnboardingPopover";
import { cn } from "@/lib/utils";

import { MenuButton } from "./AppTopBar";
import { BAR_CONTROL_CLASS } from "./controlSize";
import { useTopBarApi } from "./TopBarContext";
import { TopBarNotices } from "./TopBarNotices";

/**
 * The shell's one top bar, the top of the page card on every page at both
 * widths: the page's title on the left (a
 * page's `<AppTopBar>` portals its title, back link and a phone's start into
 * it), and on the right the same group everywhere — the notices chip,
 * the language, the bell and Setup last, each mounted once here so it reads once per shell.
 * The credit balance is not here: Billing is a link in the menu. A chat session hides it from md (`className`): its own header row is the card's top. The shell sets its height, and the bar stays above the scrolling
 * `<main>`. The Setup panel opens over the page.
 *
 * The notices chip mounts when its read answers, to the left of the bell and
 * Setup: shown at once, those two would move left under the user's eye (CLS on
 * every page). So the group stays invisible — laid out, unseen —
 * until that read is known, then shows in its final place.
 * Setup shows on every page, Home too. A read that hangs
 * holds the group at most `HOLD_CAP_MS`.
 */
export function TopBarFrame({ className }: { className?: string }) {
  const api = useTopBarApi();
  const [noticesReady, setNoticesReady] = useState(false);
  const [capped, setCapped] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setCapped(true), HOLD_CAP_MS);
    return () => window.clearTimeout(timer);
  }, []);
  // Once shown it stays: a later re-read (tab focus) never hides it again.
  const [shown, setShown] = useState(false);
  if (!shown && (capped || noticesReady)) setShown(true);
  return (
    <header
      data-testid="app-header"
      className={cn(
        "relative z-30 flex h-[var(--app-topbar-h)] shrink-0 items-center gap-2 max-sm:gap-1 border-b border-line2 px-4 pt-[env(safe-area-inset-top)] md:pt-0",
        BAR_CONTROL_CLASS,
        className,
      )}
    >
      <MenuButton className="-ml-2 shrink-0 md:hidden" />
      <div ref={api?.setTarget} className="flex min-w-0 flex-1 items-center gap-2 max-sm:gap-1" />
      <div
        data-testid="app-header-items"
        data-settled={shown ? "true" : "false"}
        className={cn("flex shrink-0 items-center gap-1 max-sm:gap-0.5", !shown && "invisible")}
      >
        <TopBarNotices onReady={setNoticesReady} />
        <LanguageSwitcher iconBelowSm />
        <NotificationBell />
        {/* Last, after the icons. */}
        <OnboardingPopover />
      </div>
    </header>
  );
}

/** The longest the right-hand group waits for the notices. */
const HOLD_CAP_MS = 2500;
