"use client";

import { useId, useLayoutEffect, type ReactNode } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useIntl } from "react-intl";
import { ArrowLeft } from "lucide-react";
import { HiOutlineMenuAlt1 } from "@/components/ui/reactIconsSubset";

import { Button } from "@/components/ui/button";
import { useMobileSidebar } from "@/contexts/MobileSidebarContext";
import { cn } from "@/lib/utils";

import { useTopBarApi, useTopBarState } from "./TopBarContext";

export interface TopBarBack {
  href: string;
  label: string;
  /** Below sm, an arrow-only 36px button (the label stays its accessible name),
   *  so a long title keeps the row instead of both truncating. */
  iconBelowSm?: boolean;
}

export interface AppTopBarProps {
  /** A compact ← link before the title. */
  back?: TopBarBack;
  /** The page's title: the page's single `<h1>`, compact, truncating. */
  title?: ReactNode;
  /** Below md only, after the title: a phone's own control (the Chats button on the agent's routes). */
  start?: ReactNode;
  /** Below sm the title gives way (a phone's start needs the room; the title stays its accessible name). */
  hideTitleBelowSm?: boolean;
}

/**
 * The one component a page renders to declare its part of the top bar: its
 * title, a back link, a phone's start. The frame
 * (`TopBarFrame`, in the shell) draws the bar and the right-hand items, the
 * same on every page; this portals the page's nodes into it. The most
 * recently mounted declaration renders. Outside the app shell (no provider)
 * it renders nothing.
 */
export function AppTopBar({ back, title, start, hideTitleBelowSm }: AppTopBarProps) {
  const id = useId();
  const api = useTopBarApi();
  const state = useTopBarState();

  const register = api?.register;
  const unregister = api?.unregister;
  useLayoutEffect(() => {
    register?.(id);
    return () => unregister?.(id);
  }, [register, unregister, id]);

  if (!state?.target || state.activeId !== id) return null;

  const hasTitle = title != null && title !== false;
  return createPortal(
    <>
      {back && <BackLink back={back} />}
      {hasTitle && <h1 className={cn(TITLE_CLASS, hideTitleBelowSm && "max-sm:sr-only")}>{title}</h1>}
      {start != null && start !== false && <div className="contents md:hidden">{start}</div>}
    </>,
    state.target,
  );
}

export const TITLE_CLASS = "min-w-0 truncate font-display text-lg max-sm:text-base font-title tracking-[-0.03em] text-foreground";

function BackLink({ back }: { back: TopBarBack }) {
  return (
    <Link
      href={back.href}
      data-topbar-control
      aria-label={back.iconBelowSm ? back.label : undefined}
      className={cn(
        "-ml-1 flex min-w-0 items-center gap-1 px-1 py-1 text-sm text-dim transition-colors hover:text-spot-text",
        back.iconBelowSm &&
          "max-sm:size-9 max-sm:shrink-0 max-sm:justify-center max-sm:px-0 max-sm:hover:bg-muted",
      )}
    >
      <ArrowLeft className="size-4 shrink-0" aria-hidden />
      <span className={cn("truncate", back.iconBelowSm && "hidden sm:inline")}>{back.label}</span>
    </Link>
  );
}

/**
 * Opens the mobile sidebar: the frame puts one at the start of the mobile bar.
 * `data-ph-dead-click-ignore` keeps it out of product analytics `$dead_click`: React
 * opens the sidebar inside the click handler, before the analytics library stamps the
 * click, so every tap read as dead (analyticsRoutes.ts).
 */
export function MenuButton({ className, size = "icon" }: { className?: string; size?: "icon" | "icon-sm" }) {
  const intl = useIntl();
  const { toggleMobile } = useMobileSidebar();
  return (
    <Button
      variant="ghost"
      size={size}
      aria-label={intl.formatMessage({ id: "topbar.open_menu", defaultMessage: "Open menu" })}
      onClick={toggleMobile}
      data-ph-dead-click-ignore=""
      className={cn("text-muted-foreground hover:bg-transparent hover:text-foreground", className)}
    >
      <HiOutlineMenuAlt1 className={size === "icon-sm" ? "size-5" : "size-[22px]"} />
    </Button>
  );
}
