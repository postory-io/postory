"use client";

import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import { AppTopBar } from "./topbar/AppTopBar";

export interface PageHeaderProps {
  /** The page's title: the shell bar's `<h1>`, the page's only one. */
  title: ReactNode;
  /** Below md, the bar's phone control after the title (a side panel's Sheet button: `AppTopBar start`). */
  start?: ReactNode;
  /** The page's own actions, right-aligned on the page's first row. */
  actions?: ReactNode;
  /** Under the actions row, same width: tabs, filters, a mode switch. */
  below?: ReactNode;
  className?: string;
}

/**
 * A page's head. The title goes to the shell's one bar, as on every page
 * (every page has its title in the bar, no description, no
 * icon); in the page stay only its own actions and what goes under them. With
 * neither, it is the 16/24px the content keeps under the bar.
 *
 * Render it as the first child of `PageBody`, which gives it the page's width.
 */
export function PageHeader({ title, start, actions, below, className }: PageHeaderProps) {
  const hasActions = actions != null && actions !== false;
  const hasBelow = below != null && below !== false;
  return (
    <div data-testid="page-header" className={cn("pt-4 md:pt-6", (hasActions || hasBelow) && "mb-6", className)}>
      <AppTopBar title={title} start={start} />
      {hasActions && (
        <div data-testid="page-header-actions" className="flex flex-wrap items-center justify-end gap-2">
          {actions}
        </div>
      )}
      {hasBelow && <div className={cn(hasActions && "mt-4")}>{below}</div>}
    </div>
  );
}
