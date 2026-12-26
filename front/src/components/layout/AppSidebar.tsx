"use client";

import { useRef, useState } from "react";
import { useIntl } from "react-intl";
import Link from "next/link";
import { UserAvatar } from "./UserAvatar";
import { usePathname } from "@/lib/i18n/usePathname";
import { Button } from "@/components/ui/button";
import { Logo, LogoMark } from "@/components/Logo";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Check, LogOut, X, Sun, Moon } from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import {
  AddAccountMenuItem,
  OtherAccountsList,
  RemoveAccountConfirmDialog,
  useAccountSwitcher,
} from "@/components/auth/account-switcher";
import { useThemeControl } from "@/components/providers/useThemeControl";
import { cn } from "@/lib/utils";
import { ProcessingTasksPoller } from "./ProcessingTasksPoller";
import { AccountMenuHelp, type HelpKind } from "@/components/layout/AppSidebarHelp";
import { PlanLabel } from "@/components/billing/plans/PlanLabel";
import { FeedbackModal } from "@/components/feedback/FeedbackModal";
import { AccountMenuExtra, BILLING_NAV } from "@/components/layout/billingNav";
import { APP_NAV, RAIL_WIDTH_CLASS, SETTINGS_NAV, isNavItemActive, type NavItem } from "./app-nav";
import { navigateSameRoute } from "./sameRouteNav";
import { useDrawerFocus } from "./useDrawerFocus";
import { useIsMobile } from "@/hooks/useIsMobile";

interface AppSidebarProps {
  isMobileOpen: boolean;
  onMobileClose: () => void;
}

/**
 * One nav item. From md, a rail tile: the icon over its label, centred; the
 * active one is a filled rounded tile (the ink inverted).
 * The chassis zeroes every named radius (globals.css), so the rail's rounding
 * is spelled in px — we asked for this rail's rounded look,
 * then 20% narrower (116 → 92px, same day). A long label wraps
 * to a second short line rather than being cut. Below md the menu is a full
 * drawer ("classic menu on mobile … the vertical stick only
 * for desktop"), so the item is a row — icon then label — in the side panels'
 * row look (Folders, Channels).
 * On a short screen (`short:`, a phone held sideways) the rail gives up its
 * logo and its air, so every item and the account menu stay in sight.
 */
const tileClass = (active: boolean) =>
  cn(
    "relative flex h-11 w-full items-center gap-3 rounded-[10px] px-3 transition-colors",
    "md:h-auto md:flex-col md:gap-1 md:rounded-[12px] md:px-0.5 md:pb-1.5 md:pt-2 md:text-center short:gap-0.5 short:py-[3px]",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    active ? "bg-foreground text-background" : "text-foreground hover:bg-foreground/[0.06] md:text-dim md:hover:text-foreground",
  );

// A word longer than the 92px rail's tile ("…") hyphenates by the
// page's lang onto a second line instead of overflowing.
const tileLabelClass =
  "min-w-0 truncate text-[15px] font-medium md:max-w-full md:overflow-visible md:whitespace-normal md:hyphens-auto md:break-words md:text-[11px] md:leading-[1.2] md:tracking-[-0.01em] short:overflow-hidden short:whitespace-nowrap short:text-[10px]";

function RailLink({
  item,
  isMobileOpen,
  onMobileClose,
}: {
  item: NavItem;
  isMobileOpen: boolean;
  onMobileClose: () => void;
}) {
  const intl = useIntl();
  const pathname = usePathname();
  const active = isNavItemActive(item, pathname);
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      onClick={(event) => {
        if (isMobileOpen) onMobileClose();
        navigateSameRoute(event, item.href);
      }}
      className={tileClass(active)}
    >
      <item.icon className="size-5 shrink-0 short:size-[18px]" strokeWidth={1.5} />
      <span className={tileLabelClass}>{intl.formatMessage(item.label)}</span>
    </Link>
  );
}

export function AppSidebar({ isMobileOpen, onMobileClose }: AppSidebarProps) {
  const intl = useIntl();
  const { user, logout } = useAuth();
  // An account with no plan is never read-only: the banner offers it the plan.
  const {
    accountMenuOpen,
    setAccountMenuOpen,
    otherAccounts,
    isFull,
    canAddAccount,
    switchAccount,
    requestRemove,
    openAddAccount,
    confirmRemoveOpen,
    pendingRemoveAccount,
    cancelRemove,
    confirmRemove,
  } = useAccountSwitcher();
  const { mounted, isDark, label: themeLabel, toggleTheme } = useThemeControl();
  const [helpKind, setHelpKind] = useState<HelpKind>("bug");
  const [helpOpen, setHelpOpen] = useState(false);
  const accountTriggerRef = useRef<HTMLButtonElement>(null);

  // Below md the rail is an off-canvas drawer: closed, it is inert (out of
  // the tab order and the accessibility tree — a transform alone left Tab on
  // links off-screen, UX); open, it takes focus and Escape. From md up
  // it is the always-visible rail and none of this applies.
  const isMobile = useIsMobile() === true;
  const drawerRef = useRef<HTMLElement>(null);
  useDrawerFocus(isMobile && isMobileOpen, drawerRef, onMobileClose);

  const avatarAlt = intl.formatMessage({ id: "sidebar.user_avatar", defaultMessage: "User avatar" });

  const getUserInitials = () => {
    if (user?.name) return user.name.charAt(0).toUpperCase();
    if (user?.email) return user.email.charAt(0).toUpperCase();
    return "U";
  };

  return (
    <>
      {/* Headless, app-wide, and deliberately mounted here: it polls active
          tasks every 4s for the whole shell. It has nothing to do with the nav
          and must survive any nav restructure. */}
      <ProcessingTasksPoller />

      {/* Mobile backdrop */}
      <div
        className={cn(
          "fixed inset-0 z-40 bg-black/50 md:hidden transition-opacity duration-300",
          isMobileOpen ? "opacity-100" : "opacity-0 pointer-events-none"
        )}
        onClick={onMobileClose}
        aria-hidden="true"
      />

      <aside
        ref={drawerRef}
        inert={isMobile && !isMobileOpen}
        data-testid="app-sidebar"
        // The plan as the sidebar currently believes it to be. `refreshUser()`
        // after a checkout return has to move this tree, which is rendered by a
        // SIBLING of the subscription page — copy-free proof that it did.
        data-plan={user?.plan ?? "free"}
        className={cn(
          "fixed left-0 top-0 z-50 flex h-[100dvh] w-[min(88vw,300px)] flex-col transition-transform duration-300 md:p-2",
          RAIL_WIDTH_CLASS,
          isMobileOpen ? "translate-x-0" : "-translate-x-full rtl:translate-x-full md:translate-x-0 rtl:md:translate-x-0"
        )}
      >
        {/* From md, the rail: one rounded panel, always compact (no collapse
            toggle), on the same surface as the page's card beside it. Below md,
            a full-height drawer edge to edge, as the side panels' Sheets. */}
        <div className="flex min-h-0 flex-1 flex-col border-r border-line2 bg-background text-foreground md:rounded-[18px] md:border md:px-1.5 md:py-3 short:py-1">
          {/* Below md, the drawer's head: the logo, then Close at the end, over a rule (the Sheets' head). */}
          <div className="flex shrink-0 items-center justify-between border-b border-line2 px-4 py-3 md:block md:border-0 md:p-0 short:hidden">
            <Link
              href="/app"
              aria-label="Postory"
              onClick={isMobileOpen ? onMobileClose : undefined}
              className="flex h-10 shrink-0 items-center rounded-[12px] md:size-10 md:justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:mx-auto"
            >
              <LogoMark className="hidden h-[30px] w-5 md:block" />
              <Logo className="text-ink md:hidden" />
            </Link>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onMobileClose}
              aria-label={intl.formatMessage({ id: "sidebar.close_menu", defaultMessage: "Close menu" })}
              className="text-dim hover:text-foreground hover:bg-transparent md:hidden"
            >
              <X className="size-5" strokeWidth={1.5} />
            </Button>
          </div>

          {/* The main items. Scrolls on a short window; its tiles keep their
              focus ring inset so nothing sticks out of the scroll box. */}
          <nav className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto overflow-x-hidden px-3 pt-4 [scrollbar-width:none] md:mt-4 md:px-0 md:pt-0 short:mt-0 short:gap-px [&::-webkit-scrollbar]:hidden">
            {APP_NAV.map((item) => (
              <RailLink key={item.href} item={item} isMobileOpen={isMobileOpen} onMobileClose={onMobileClose} />
            ))}
          </nav>

          {/* The foot: Billing, Settings and the account menu, which holds Help.
              Notifications live in the top bar. */}
          <div className="flex shrink-0 flex-col items-stretch gap-1 border-t border-line2 px-3 pb-3 pt-2 md:border-0 md:px-0 md:pb-0 short:gap-px short:pt-px">
            {BILLING_NAV && <RailLink item={BILLING_NAV} isMobileOpen={isMobileOpen} onMobileClose={onMobileClose} />}
            <RailLink item={SETTINGS_NAV} isMobileOpen={isMobileOpen} onMobileClose={onMobileClose} />

            <DropdownMenu open={accountMenuOpen} onOpenChange={setAccountMenuOpen}>
              <DropdownMenuTrigger asChild>
                <button
                  ref={accountTriggerRef}
                  type="button"
                  data-testid="account-menu-trigger"
                  aria-label={user?.name || user?.email || intl.formatMessage({ id: "sidebar.user_fallback", defaultMessage: "User" })}
                  className="tap-target mt-1 flex w-full items-center gap-3 rounded-[10px] px-2 py-1.5 text-left transition-colors hover:bg-foreground/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:mx-auto md:w-auto md:rounded-full md:p-0 md:transition-opacity md:hover:bg-transparent md:hover:opacity-85 md:focus-visible:ring-offset-2 md:focus-visible:ring-offset-panel"
                >
                  <UserAvatar
                    src={user?.avatar_url}
                    alt={user?.name || avatarAlt}
                    initials={getUserInitials()}
                    className="shrink-0 short:size-7"
                  />
                  {/* Below md the drawer has room for who is signed in. */}
                  {user && (
                    <span className="flex min-w-0 flex-1 flex-col leading-tight md:hidden">
                      <span className="truncate text-sm font-semibold text-foreground">
                        {user.name || user.email.split("@")[0]}
                      </span>
                      <span className="truncate text-xs text-muted-foreground">{user.email}</span>
                    </span>
                  )}
                </button>
              </DropdownMenuTrigger>
              {/* Beside the rail from md; above the drawer's foot below it, where "right" would leave the screen. */}
              <DropdownMenuContent
                side={isMobile ? "top" : "right"}
                align={isMobile ? "start" : "end"}
                sideOffset={isMobile ? 8 : 36}
                className="w-72"
              >
                {user && (
                  <div className="flex items-center gap-3 px-2 py-2">
                    <UserAvatar
                      src={user?.avatar_url}
                      alt={user?.name || avatarAlt}
                      initials={getUserInitials()}
                      className="shrink-0"
                    />
                    <div className="flex min-w-0 flex-1 flex-col leading-tight">
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="truncate text-sm font-semibold text-foreground">
                          {user.name || user.email.split("@")[0]}
                        </span>
                        <PlanLabel />
                      </span>
                      <span
                        data-testid="active-account-email"
                        className="truncate text-xs text-muted-foreground"
                      >
                        {user.email}
                      </span>
                    </div>
                    <Check className="size-4 text-run-text shrink-0" strokeWidth={2.5} />
                  </div>
                )}

                <OtherAccountsList
                  accounts={otherAccounts}
                  onSwitch={switchAccount}
                  onRequestRemove={requestRemove}
                />

                {canAddAccount && (
                  <>
                    <DropdownMenuSeparator />
                    <AddAccountMenuItem isFull={isFull} onAdd={openAddAccount} tooltipSide="right" />
                  </>
                )}

                <DropdownMenuSeparator />
                {mounted && (
                  <DropdownMenuItem
                    onSelect={(e) => {
                      e.preventDefault();
                      toggleTheme();
                    }}
                    className="cursor-pointer"
                  >
                    {isDark ? <Sun className="mr-2 size-4" /> : <Moon className="mr-2 size-4" />}
                    {themeLabel}
                  </DropdownMenuItem>
                )}
                <AccountMenuExtra user={user ?? null} />
                <AccountMenuHelp
                  isMobile={isMobile}
                  onPick={(kind) => {
                    setHelpKind(kind);
                    setHelpOpen(true);
                  }}
                />
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={() => logout()} className="text-block-text focus:text-block-text">
                  <LogOut className="mr-2 size-4" />
                  {otherAccounts.length > 0
                    ? intl.formatMessage({ id: "sidebar.log_out_this_account", defaultMessage: "Log out this account" })
                    : intl.formatMessage({ id: "sidebar.log_out", defaultMessage: "Log out" })}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>

          <FeedbackModal open={helpOpen} onOpenChange={setHelpOpen} kind={helpKind} returnFocusRef={accountTriggerRef} />

          <RemoveAccountConfirmDialog
            open={confirmRemoveOpen}
            account={pendingRemoveAccount}
            onCancel={cancelRemove}
            onConfirm={confirmRemove}
          />
        </div>
      </aside>
    </>
  );
}
