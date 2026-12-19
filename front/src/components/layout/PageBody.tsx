import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * The width a page's content runs to, inside the shell's one `px-4` edge.
 * A capped page (`wide`, `narrow`) is centred in the space right of the
 * sidebar (the 09-25 left-aligned bodies left the scans
 * hugging the left edge); `full` runs edge to edge.
 * - `full`  — the working surfaces (calendar, drafts, studio) and the
 *   accounts list, whose card grid fills whatever width it gets.
 * - `wide`  — `max-w-6xl`, centred: tool landings, reports, AI apps.
 * - `narrow` — `max-w-3xl`, centred: notifications,
 *   callbacks; settings and account detail pass `align="start"`,
 *   since they were left-aligned before PageBody existed.
 */
export type PageWidth = "full" | "wide" | "narrow";

const WIDTH_CLASS: Record<PageWidth, string> = {
  full: "",
  wide: "max-w-6xl",
  narrow: "max-w-3xl",
};

/**
 * A page's body: the edge, the page's width and its alignment. It wraps the
 * `PageHeader` too, so the title, its tabs and the content share one width.
 */
export function PageBody({
  width,
  align = "center",
  className,
  children,
  ...data
}: {
  width: PageWidth;
  /** A capped width is centred unless a page asks to start at the left edge. */
  align?: "center" | "start";
  className?: string;
  children: ReactNode;
  /** `data-*` attributes for tests and styling hooks. */
  [data: `data-${string}`]: string | undefined;
}) {
  return (
    <div
      {...data}
      className={cn(
        "w-full px-4 pb-8",
        WIDTH_CLASS[width],
        width !== "full" && align === "center" && "mx-auto",
        className,
      )}
    >
      {children}
    </div>
  );
}
