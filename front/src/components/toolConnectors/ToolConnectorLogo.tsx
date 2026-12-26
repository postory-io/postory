import { cn } from "@/lib/utils"

/**
 * The catalog's `logo` keys with the service's own colour logo in `public/tool-connectors/`
 * ("…"). `bleed`: the logo is a full app-icon shape
 * (its own background), shown edge to edge; else it sits on a white tile, as the service shows it.
 */
const LOGOS: Record<string, { file: string; bleed?: boolean }> = {
  socialscraper: { file: "socialscraper.svg" },
  notion: { file: "notion.svg" },
  canva: { file: "canva.svg", bleed: true },
  airtable: { file: "airtable.svg" },
  miro: { file: "miro.svg", bleed: true },
  trello: { file: "trello.svg", bleed: true },
  beehiiv: { file: "beehiiv.png", bleed: true },
  descript: { file: "descript.svg" },
  zapier: { file: "zapier.png", bleed: true },
  higgsfield: { file: "higgsfield.png", bleed: true },
  heygen: { file: "heygen.png" },
  suno: { file: "suno.png" },
  elevenlabs: { file: "elevenlabs.svg" },
  minimax: { file: "minimax.png", bleed: true },
  make: { file: "make.svg" },
  clickup: { file: "clickup.svg" },
  monday: { file: "monday.svg" },
  readwise: { file: "readwise.png", bleed: true },
  wordpress: { file: "wordpress.svg" },
  webflow: { file: "webflow.svg" },
  wix: { file: "wix.png" },
  granola: { file: "granola.png", bleed: true },
  fireflies: { file: "fireflies.png" },
  cloudinary: { file: "cloudinary.svg" },
  apify: { file: "apify.svg" },
}

const SIZES = {
  xs: { tile: "size-4 rounded-[4px]", pad: "p-px", letter: "text-[9px]" },
  sm: { tile: "size-6 rounded-md", pad: "p-1", letter: "text-[11px]" },
  md: { tile: "size-10 rounded-lg", pad: "p-2", letter: "text-base" },
} as const

/**
 * A connector's logo: the service's colour logo where the catalog has one, else (a custom
 * connector) its first letter in a neutral tile. Brand colours stay inside the tile; the chrome
 * around it is the caller's, in the app palette (as `AiClientLogo`). Decorative: its name is
 * always beside it.
 */
export function ToolConnectorLogo({ logo, name, size = "md", className }: { logo?: string | null; name: string; size?: keyof typeof SIZES; className?: string }) {
  const known = logo ? LOGOS[logo] : undefined
  const s = SIZES[size]
  if (known) {
    return (
      <span
        aria-hidden
        data-testid="tool-connector-logo"
        className={cn("inline-flex shrink-0 items-center justify-center overflow-hidden", s.tile, !known.bleed && cn("border border-black/10 bg-white", s.pad), className)}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- a static local logo, no optimisation needed */}
        <img src={`/tool-connectors/${known.file}`} alt="" className="size-full object-contain" draggable={false} />
      </span>
    )
  }
  return (
    <span
      aria-hidden
      data-testid="tool-connector-logo"
      className={cn("inline-flex shrink-0 items-center justify-center border border-line2 bg-card text-ink", s.tile, className)}
    >
      <span className={cn("font-display font-bold leading-none", s.letter)}>{(name.trim()[0] ?? "?").toUpperCase()}</span>
    </span>
  )
}
