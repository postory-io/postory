import { McpIcon } from "@/components/layout/app-nav";

import { cn } from "@/lib/utils";

/**
 * The MCP logo in a small rounded tile that inverts against the theme: a black
 * tile with a white mark in light mode, a white tile with a black mark in dark
 * mode. The app's own foreground/background tokens, so no new colour.
 */
interface McpLogoTileProps {
  /** Tile size and radius, e.g. `size-7 rounded-lg`. */
  className?: string;
  /** Mark size inside the tile. */
  iconClassName?: string;
}

export function McpLogoTile({ className, iconClassName }: McpLogoTileProps) {
  return (
    <span
      aria-hidden="true"
      data-testid="mcp-logo-tile"
      className={cn(
        "inline-flex size-6 shrink-0 items-center justify-center rounded-lg bg-foreground text-background",
        className
      )}
    >
      <McpIcon className={cn("size-3.5", iconClassName)} />
    </span>
  );
}
