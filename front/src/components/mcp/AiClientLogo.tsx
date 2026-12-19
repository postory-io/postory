import { useId } from "react";

import { cn } from "@/lib/utils";

import type { BrandKey } from "./aiClientBrands";
import { BrandMark } from "./BrandMark";
import { McpLogoTile } from "./McpLogoTile";
import { resolveAiClient } from "./resolveAiClient";

/**
 * The logo of the AI app behind something — a draft, a delivery, a connected
 * grant — in its brand tile.
 *
 * Give it the app's self-declared `clientName` (resolved by `resolveAiClient`)
 * or a `brandKey` you already have. An app that resolves to no known product
 * gets the theme-inverting MCP tile (`McpLogoTile`), the app's own
 * foreground/background, rather than the guide's white MCP tile: in the app it
 * stands for "an AI app", not for a product. Brand colours stay inside the
 * tile; the chrome around it is the caller's, in the app palette.
 *
 * Decorative (`aria-hidden`): every caller shows the app's name beside it.
 * Server-safe — `useId` only namespaces the Gemini/Grok gradient ids.
 */
export type AiClientLogoSize = "xs" | "sm" | "card" | "md" | "lg";

/** Tile + glyph classes per size — shared with `AiAppsMark`, so a pair and a
 *  single logo of the same size line up. */
export const AI_CLIENT_LOGO_SIZES: Record<AiClientLogoSize, { tile: string; glyph: string; frame: string }> = {
  // Fits inside an 11px chip line without growing it.
  xs: { tile: "size-3.5 rounded-[4px]", glyph: "size-2.5 text-[6px]", frame: "1px" },
  sm: { tile: "size-5 rounded-[6px]", glyph: "size-3 text-[8px]", frame: "1.5px" },
  // `sm` + 20%: the connected-app card on /settings/mcp.
  card: { tile: "size-6 rounded-md", glyph: "size-[14.5px] text-[9.5px]", frame: "1.75px" },
  md: { tile: "size-7 rounded-lg", glyph: "size-4 text-[10px]", frame: "2px" },
  // Home's AI apps rows: level with the 32px account avatars above them.
  lg: { tile: "size-8 rounded-lg", glyph: "size-[18px] text-[11px]", frame: "2px" },
};

interface AiClientLogoProps {
  /** The OAuth client's self-declared name. Ignored when `brandKey` is given. */
  clientName?: string | null;
  brandKey?: BrandKey;
  size?: AiClientLogoSize;
  className?: string;
}

export function AiClientLogo({ clientName, brandKey, size = "sm", className }: AiClientLogoProps) {
  const scope = `ai-client-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const brand = brandKey ?? resolveAiClient(clientName).brandKey;
  const { tile, glyph, frame } = AI_CLIENT_LOGO_SIZES[size];

  return (
    <span
      aria-hidden="true"
      data-testid="ai-client-logo"
      data-brand={brand}
      className={cn("inline-flex shrink-0", className)}
    >
      {brand === "mcp" ? (
        <McpLogoTile className={tile} iconClassName={glyph} />
      ) : (
        <BrandMark
          brand={brand}
          scope={scope}
          className={tile}
          glyphClassName={glyph}
          frameWidth={frame}
        />
      )}
    </span>
  );
}
