/**
 * Brand marks for the AI clients (MCP clients) Postory shows: the connect
 * guide on /features/mcp, and in the app wherever a draft, a delivery or a
 * connected grant names the app behind it (`AiClientLogo`).
 *
 * Data only: which react-icons glyph and which colours. `BrandMark` renders a
 * tile from it, `resolveAiClient` maps a self-declared OAuth `client_name` to a
 * key, and the guide's own anchors and lineup stay in
 * `app/features/mcp/brands.ts`. approved 2026-09-13 — do not redesign.
 *
 * Only real marks. Where a product ships no logo of its own in react-icons the
 * fallback is named, never drawn:
 * - Codex has no mark in react-icons → a bold ">_" terminal glyph in white on
 *   the Codex app icon's vertical lavender → blue gradient (
 *   not the OpenAI mark).
 * - Gemini CLI has no mark in react-icons → a flat-ended ">" chevron drawn in
 *   `BrandGlyph`, on its navy tile with the gradient ring.
 * - Grok Build has no mark → a ">_" glyph on Grok's black.
 * - Grok Bot has no mark in react-icons → a drawn bot face (white sphere, two
 *   capsule eyes) on near-black, from a user's reference.
 * - Muse (Meta's agent) has no mark in react-icons → its own squiggle path from
 *   muse.ai, in its blue gradient on the app icon's white.
 * - OpenClaw, Kimi and Hermes Agent have no mark in react-icons → their
 *   official marks from `vendorMarks.tsx` (OpenClaw's lobster replaced the "OC"
 *   monogram 2026-12-15, when its page needed its real mark).
 * - "Any other MCP client" → the Model Context Protocol mark.
 *
 * Colours are each vendor's own: Claude #D97757, OpenAI black, Gemini's
 * blue→purple→rose gradient, Codex lavender→blue gradient, xAI black, Cursor black, VS Code #007ACC,
 * Windsurf #0B100F / #58E5BB, MCP black.
 */
import type { IconType } from "react-icons";
import {
  PiTerminalBold,
  RiGrokAiFill,
  RiOpenaiFill,
  SiClaude,
  SiClaudecode,
  SiCursor,
  SiGooglegemini,
  SiMake,
  SiN8N,
  SiPerplexity,
  SiWindsurf,
  SiZapier,
  VscMcp,
  VscVscode,
} from "@/components/ui/reactIconsSubset";

import { HermesAgentMark, KimiMark, OpenClawMark } from "./vendorMarks";

export type BrandKey =
  | "claude"
  | "claudeCode"
  | "chatgpt"
  | "codex"
  | "gemini"
  | "geminiCli"
  | "grok"
  | "grokBuild"
  | "grokBot"
  | "muse"
  | "cursor"
  | "vscode"
  | "windsurf"
  | "openclaw"
  | "perplexity"
  | "kimi"
  | "hermesAgent"
  | "make"
  | "zapier"
  | "n8n"
  | "mcp";

interface TileColours {
  /** Any CSS `background` value — a colour or a gradient. */
  bg: string;
  /** Icon colour. `GEMINI_GRADIENT_FILL` paints the mark with its gradient. */
  fg: string;
}

export interface Brand {
  label: string;
  /** Absent → `glyph` or `monogram` renders instead (no react-icons mark). */
  Icon?: IconType;
  /** A drawn generic glyph (see `BrandGlyph`), for a mark react-icons lacks. */
  glyph?: "chevron" | "grokBot" | "muse";
  monogram?: string;
  /**
   * A gradient ring around the tile: any CSS `<image>`. When set, `rest.bg` /
   * `active.bg` are the fill inside the ring and the ring is drawn as the
   * border-box layer of the same background.
   */
  frame?: string;
  rest: TileColours;
  /** The saturated state: hover and keyboard focus in the hero row. */
  active: TileColours;
  /**
   * A calendar card's source header (`postSource.tsx`): the brand's own fill
   * with the mark in `fg`. Absent → `active`.
   */
  tint?: TileColours;
}

/** Sentinel for `fg`: fill the mark with Gemini's own gradient. */
export const GEMINI_GRADIENT_FILL = "gemini-gradient";
export const GEMINI_STOPS = ["#4285F4", "#9B72CB", "#D96570"] as const;

const WHITE = "#ffffff";
const BLACK = "#000000";

export const BRANDS: Record<BrandKey, Brand> = {
  claude: {
    label: "Claude",
    Icon: SiClaude,
    rest: { bg: "rgba(217, 119, 87, 0.16)", fg: "#D97757" },
    active: { bg: "#D97757", fg: WHITE },
  },
  claudeCode: {
    label: "Claude Code",
    Icon: SiClaudecode,
    rest: { bg: "#1f1e1d", fg: "#D97757" },
    active: { bg: "#D97757", fg: "#1f1e1d" },
  },
  chatgpt: {
    label: "ChatGPT",
    Icon: RiOpenaiFill,
    rest: { bg: WHITE, fg: BLACK },
    active: { bg: BLACK, fg: WHITE },
    // ChatGPT's own green, not the black tile.
    tint: { bg: "#10A37F", fg: WHITE },
  },
  codex: {
    label: "Codex",
    Icon: PiTerminalBold,
    // The Codex app icon's vertical lavender → periwinkle → blue ground.
    rest: { bg: "linear-gradient(to bottom, #B0A8F6, #8A9BF7 50%, #3A44F5)", fg: WHITE },
    active: { bg: "linear-gradient(to bottom, #9D93F5, #6F82F6 50%, #2A33E6)", fg: WHITE },
  },
  gemini: {
    label: "Gemini",
    Icon: SiGooglegemini,
    rest: {
      bg: "linear-gradient(135deg, rgba(66, 133, 244, 0.16), rgba(155, 114, 203, 0.16) 55%, rgba(217, 101, 112, 0.16))",
      fg: GEMINI_GRADIENT_FILL,
    },
    active: {
      bg: `linear-gradient(135deg, ${GEMINI_STOPS.join(", ")})`,
      fg: WHITE,
    },
  },
  geminiCli: {
    label: "Gemini CLI",
    // The Gemini CLI icon: navy tile, blue → lavender → coral ring, heavy
    // flat-ended ">" in blue with a lavender point. No react-icons mark exists.
    glyph: "chevron",
    frame: "linear-gradient(45deg, #4285F4, #3F8CF2 45%, #A78BE6 70%, #E0585A)",
    rest: { bg: "#1F1F2C", fg: WHITE },
    active: { bg: "#1F1F2C", fg: WHITE },
  },
  grok: {
    label: "Grok",
    Icon: RiGrokAiFill,
    rest: { bg: BLACK, fg: WHITE },
    active: { bg: WHITE, fg: BLACK },
    tint: { bg: BLACK, fg: WHITE },
  },
  grokBuild: {
    label: "Grok Build",
    // No Grok Build mark in react-icons: Grok's black ground with a ">_" cue,
    // the same way Codex sits beside ChatGPT.
    Icon: PiTerminalBold,
    rest: { bg: BLACK, fg: WHITE },
    active: { bg: WHITE, fg: BLACK },
    tint: { bg: BLACK, fg: WHITE },
  },
  grokBot: {
    label: "Grok Bot",
    // Drawn in `BrandGlyph` from a user's reference: a white
    // sphere with two capsule eyes peeking in from the bottom-right.
    glyph: "grokBot",
    rest: { bg: "#1A1A1A", fg: WHITE },
    active: { bg: "#1A1A1A", fg: WHITE },
  },
  muse: {
    label: "Muse",
    // Muse's own mark (muse.ai favicon), on its app icon's white ground.
    glyph: "muse",
    rest: { bg: WHITE, fg: "#0064E0" },
    active: { bg: WHITE, fg: "#0064E0" },
  },
  cursor: {
    label: "Cursor",
    Icon: SiCursor,
    rest: { bg: WHITE, fg: BLACK },
    active: { bg: BLACK, fg: WHITE },
  },
  vscode: {
    label: "VS Code + Copilot",
    Icon: VscVscode,
    rest: { bg: "rgba(0, 122, 204, 0.14)", fg: "#007ACC" },
    active: { bg: "#007ACC", fg: WHITE },
  },
  windsurf: {
    label: "Windsurf",
    Icon: SiWindsurf,
    rest: { bg: "#0B100F", fg: "#58E5BB" },
    active: { bg: "#58E5BB", fg: "#0B100F" },
  },
  openclaw: {
    label: "OpenClaw",
    // The red lobster on OpenClaw's own near-black.
    Icon: OpenClawMark,
    rest: { bg: "#0B1020", fg: WHITE },
    active: { bg: "#0B1020", fg: WHITE },
  },
  perplexity: {
    label: "Perplexity",
    Icon: SiPerplexity,
    rest: { bg: "#091717", fg: "#20B8CD" },
    active: { bg: "#20808D", fg: WHITE },
  },
  kimi: {
    label: "Kimi Code",
    // The app icon is its own black square.
    Icon: KimiMark,
    rest: { bg: BLACK, fg: WHITE },
    active: { bg: BLACK, fg: WHITE },
  },
  hermesAgent: {
    label: "Hermes Agent",
    Icon: HermesAgentMark,
    rest: { bg: WHITE, fg: BLACK },
    active: { bg: WHITE, fg: BLACK },
  },
  make: {
    label: "Make",
    Icon: SiMake,
    rest: { bg: "#6D00CC", fg: WHITE },
    active: { bg: "#5B00AD", fg: WHITE },
  },
  zapier: {
    label: "Zapier",
    Icon: SiZapier,
    rest: { bg: "#FF4F00", fg: WHITE },
    active: { bg: "#D94100", fg: WHITE },
  },
  n8n: {
    label: "n8n",
    Icon: SiN8N,
    rest: { bg: "#EA4B71", fg: WHITE },
    active: { bg: "#CF335C", fg: WHITE },
  },
  mcp: {
    label: "Any MCP client",
    Icon: VscMcp,
    rest: { bg: WHITE, fg: BLACK },
    active: { bg: BLACK, fg: WHITE },
  },
};
