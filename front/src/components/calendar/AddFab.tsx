"use client";
import { Plus } from "lucide-react";
import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";

/** The button's gap to the window's right edge (`right-6`) and its size (`icon-lg`, `size-12`). */
export const FAB_RIGHT_PX = 24;
export const FAB_SIZE_PX = 48;
/** The least clear space kept between the button and a floating bar beside it. */
export const FAB_GAP_PX = 12;

/**
 * Does a bar floating at the window's bottom, `rightFromRight` px from its
 * right edge, reach into the button's column (within the gap)? Only then the
 * button stands above it; else it keeps its place (no jump for nothing).
 */
export function fabOverlapsBar(rightFromRight: number | null): boolean {
  return rightFromRight !== null && rightFromRight < FAB_RIGHT_PX + FAB_SIZE_PX + FAB_GAP_PX;
}

interface AddFabProps {
  onNewPost: () => void;
  disabled?: boolean;
  /** Its test id where it stands: the calendar's (default) or Home's (`start-new-post`). */
  testId?: string;
  /** Its distance from the window's bottom edge in px, in place of the default 24px (Home lifts it over its floating composer). */
  bottomPx?: number;
}

/**
 * Floating "+" button, bottom-right: opens the composer for a new post. The
 * same button on the calendar and on Home.
 */
export function AddFab({ onNewPost, disabled, testId = "calendar-fab", bottomPx }: AddFabProps) {
  const intl = useIntl();
  return (
    <Button
      data-testid={testId}
      variant="accent"
      size="icon-lg"
      onClick={onNewPost}
      disabled={disabled}
      className="fixed bottom-[calc(1.5rem+var(--cookie-banner-reserve,0px))] right-6 z-50 shadow-float transition-[bottom] duration-200 ease-out motion-reduce:transition-none"
      style={bottomPx === undefined ? undefined : { bottom: `calc(${bottomPx}px + var(--cookie-banner-reserve, 0px))` }}
      aria-label={intl.formatMessage({ id: "calendar.add.new_post", defaultMessage: "New post" })}
    >
      <Plus className="size-5" />
    </Button>
  );
}
