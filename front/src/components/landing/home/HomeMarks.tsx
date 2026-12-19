import type { CSSProperties } from "react";

import { BrandGlyph, frameStyle, tileBackground } from "@/components/mcp/BrandMark";
import { BRANDS, GEMINI_GRADIENT_FILL } from "@/components/mcp/aiClientBrands";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { cn } from "@/lib/utils";

import { NETWORKS, type CycleKey, type Network } from "./homeData";
import { HintItem } from "@/components/ui/hint-item";

/**
 * The home page's logo tiles. Server-safe (no hooks). An AI app takes its brand's
 * saturated ("active") tile from `aiClientBrands` — the real marks, never redrawn;
 * Postory's own agent is the P mark on the lime. Sized by the caller in `em` or px
 * through `className` (home.css → .hm-tile).
 */
export function AppTile({ app, scope, className }: { app: CycleKey; scope: string; className?: string }) {
  if (app === "postory") {
    return (
      <span aria-hidden="true" className={cn("hm-tile hm-tile-postory", className)}>
        <span className="mark" />
      </span>
    );
  }
  const brand = BRANDS[app];
  const style: CSSProperties & Record<"--mark-active-fill", string> = {
    ...frameStyle(app, "0.08em"),
    background: tileBackground(app, "active"),
    color: brand.active.fg === GEMINI_GRADIENT_FILL ? "#fff" : brand.active.fg,
    "--mark-active-fill": "currentColor",
  };
  return (
    <span aria-hidden="true" className={cn("hm-tile", className)} style={style}>
      <BrandGlyph brand={app} scope={scope} className="hm-glyph" />
    </span>
  );
}

/**
 * The networks row: round icons alone, wrapping into centred rows as networks
 * are added (no names, like the AI apps row). Reads `NETWORKS`
 * unless a caller passes its own list (tests). `soon` adds the networks in
 * platform review after them, faded (no visible tag:, the faded
 * icons say enough), the caller's `soonTag` in their hint and screen-reader name —
 * never as live. The tag comes from the caller: only English pages pass `soon`, and this
 * file is also reached from the app (hardcodedLiterals.test.ts).
 */
export function NetworkRow({
  networks = NETWORKS,
  soon = [],
  soonTag = "",
}: {
  networks?: readonly Network[];
  soon?: readonly Network[];
  soonTag?: string;
}) {
  return (
    <ul className="hm-nets">
      {networks.map((network) => (
        <HintItem key={network.key} hint={network.pillLabel ?? network.label}>
          <PlatformBadge platform={network.key} size={32} iconSize={16} className="hm-net" />
          <span className="sr-only">{network.pillLabel ?? network.label}</span>
        </HintItem>
      ))}
      {soon.map((network) => (
        <HintItem key={network.key} hint={soonTag ? `${network.label} — ${soonTag}` : network.label} className="hm-net-soon">
          <PlatformBadge platform={network.key} size={32} iconSize={16} className="hm-net" />
          <span className="sr-only">{soonTag ? `${network.label}, ${soonTag}` : network.label}</span>
        </HintItem>
      ))}
    </ul>
  );
}
