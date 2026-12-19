import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { cache } from "react";

import { ImageResponse } from "next/og";

import { cardText } from "./linkCardText";
import { atHandle } from "./platformNames";
import { SHARE_CARD_SIZE } from "./shareCard";
import drawn from "@/lib/shareCards.json";
import palette from "./theme/palette.json";

/**
 * The preview picture of a link someone shares from the app: a post (/p), a
 * post for review (/r), a chat (/share). Drawn at request time in the share
 * cards' look (`scripts/og-cards`), whose paper and network marks it is
 * composed from; the words are the post's.
 *
 * Only what the page behind the link shows is drawn. Nothing is fetched from a
 * third party: the fonts are files, and the post's picture and avatar come
 * through our own `/_next/image`, which takes only the hosts of
 * `next.config.ts` and answers a size and a format the renderer reads.
 * Never cached, as the pages: a link turned off stops showing its post.
 */

const PARTS: Record<string, string> = drawn.parts;
const { ink, dim, bg, spot, "spot-ink": spotInk } = palette.light;

const file = cache((path: string) => readFile(join(process.cwd(), "public", path)));
const dataUrl = (bytes: Buffer, type: string) => `data:${type};base64,${bytes.toString("base64")}`;
const part = async (name: string) => dataUrl(await file(PARTS[name]), "image/png");

/** A picture the page shows, at `width` px of `next/image`'s own sizes; null when it cannot be read. */
async function picture(url: string | null | undefined, width: number): Promise<string | null> {
  if (!url) return null;
  try {
    const query = new URLSearchParams({ url, w: String(width), q: "90" });
    const res = await fetch(`http://127.0.0.1:${process.env.PORT || 5550}/_next/image?${query}`, {
      headers: { Accept: "image/jpeg,image/png" },
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
    const type = res.headers.get("content-type") ?? "";
    if (!res.ok || !/^image\/(jpeg|png)$/.test(type)) return null;
    return dataUrl(Buffer.from(await res.arrayBuffer()), type);
  } catch {
    // The card without its picture still says whose post it is.
    return null;
  }
}

export interface LinkCardAccount {
  platform?: string | null;
  handle?: string | null;
  display_name?: string | null;
  avatar_url?: string | null;
}

interface CardMedia {
  url?: string | null;
  media_type: string;
  mime_type: string;
}

/** The first version's words, its first photo, and whether it opens with a video: what a post's card shows. */
export function postCard(accounts: readonly (LinkCardAccount & { parts: readonly { kind: string; text: string; media: readonly CardMedia[] }[] })[]) {
  const thread = accounts[0]?.parts.filter((p) => p.kind === "thread") ?? [];
  const media = thread.flatMap((p) => p.media).filter((m) => m.url);
  const isVideo = (m: CardMedia) => m.media_type === "video" || m.mime_type.startsWith("video/");
  return {
    accounts,
    text: thread.find((p) => p.text.trim())?.text ?? "",
    image: media.find((m) => !isVideo(m))?.url ?? null,
    video: media.some(isVideo),
  };
}

/** The headline's size: what its length leaves room for in the column. */
function headline(text: string, wide: boolean): { fontSize: number; lineClamp: number } {
  const sizes = wide
    ? ([[50, 84, 3], [110, 66, 4], [170, 54, 5]] as const)
    : ([[36, 70, 4], [80, 54, 5], [140, 44, 6]] as const);
  const [, fontSize, lineClamp] = sizes.find(([chars]) => text.length <= chars) ?? ([0, wide ? 46 : 38, wide ? 6 : 7] as const);
  return { fontSize, lineClamp };
}

export async function linkCard({
  text,
  fallback,
  accounts = [],
  note,
  image,
  video = false,
}: {
  text: string;
  /** The headline when the post has no words the card can draw. */
  fallback: string;
  accounts?: readonly LinkCardAccount[];
  /** The line under the headline when no account is named. */
  note?: string;
  image?: string | null;
  video?: boolean;
}): Promise<ImageResponse> {
  const [first] = accounts;
  const networks = [...new Set(accounts.map((a) => a.platform).filter((p): p is string => !!p && p in PARTS))].slice(0, 6);
  const [paper, manrope, inter, shot, avatar, ...marks] = await Promise.all([
    part("paper"),
    file("fonts/cards/manrope-800.ttf"),
    file("fonts/cards/inter-500.ttf"),
    picture(image, 1080),
    picture(first?.avatar_url, 128),
    ...networks.map(part),
  ]);
  // The first network sits on the avatar; the others (or, with no avatar, all) follow the name.
  const badge = avatar ? marks[0] : null;
  const discs = avatar ? marks.slice(1) : marks;
  const beside = !!shot || video;
  // A line's last short word stays with the one before it: no line of one word.
  const words = (cardText(text, beside ? 200 : 190) || fallback).replace(/ (\S{1,9})(?=\n|$)/g, "\u00a0$1");
  const named = first && (first.handle || first.display_name);
  const who = (named && cardText(atHandle(first.handle, first.platform, first.display_name), 40)) || note;

  return new ImageResponse(
    (
      <div style={{ display: "flex", position: "relative", width: "100%", height: "100%", backgroundColor: bg, color: ink, fontFamily: "Inter" }}>
        {/* eslint-disable-next-line @next/next/no-img-element, jsx-a11y/alt-text -- drawn into a picture, never HTML */}
        <img src={paper} width={1200} height={630} style={{ position: "absolute", left: 0, top: 0 }} />
        <div style={{ position: "absolute", left: 72, top: 128, width: beside ? 540 : 1040, height: 318, display: "flex", alignItems: "center" }}>
          <div
            style={{
              display: "block",
              fontFamily: "Manrope",
              letterSpacing: "-0.028em",
              lineHeight: 1.12,
              whiteSpace: "pre-wrap",
              textWrap: words.length <= 110 ? "balance" : "wrap",
              overflowWrap: "anywhere",
              ...headline(words, !beside),
            }}
          >
            {words}
          </div>
        </div>
        <div style={{ position: "absolute", left: 72, bottom: 64, height: 72, display: "flex", alignItems: "center", fontSize: 30, color: dim }}>
          {/* eslint-disable @next/next/no-img-element, jsx-a11y/alt-text */}
          {avatar && (
            <div style={{ display: "flex", position: "relative", width: 72, height: 72, marginRight: 22 }}>
              <img src={avatar} width={72} height={72} style={{ borderRadius: 36, objectFit: "cover" }} />
              {badge && <img src={badge} width={38} height={38} style={{ position: "absolute", right: -8, bottom: -5, borderRadius: 19, border: `4px solid ${bg}` }} />}
            </div>
          )}
          <div style={{ display: "block", maxWidth: !beside ? 760 : avatar || discs.length ? 330 : 520, marginRight: 20, lineClamp: 1, wordBreak: "break-all" }}>{who}</div>
          {discs.map((mark, i) => (
            <img key={i} src={mark} width={48} height={48} style={{ marginLeft: i ? -12 : 0, borderRadius: 24, border: `4px solid ${bg}` }} />
          ))}
          {/* eslint-enable @next/next/no-img-element, jsx-a11y/alt-text */}
        </div>
        {shot && (
          // eslint-disable-next-line @next/next/no-img-element, jsx-a11y/alt-text
          <img src={shot} width={500} height={574} style={{ position: "absolute", right: 28, top: 28, borderRadius: 36, objectFit: "cover" }} />
        )}
        {!shot && video && (
          <div style={{ position: "absolute", right: 100, top: 109, width: 412, height: 412, borderRadius: 92, backgroundColor: spot, display: "flex", alignItems: "center", justifyContent: "center", boxShadow: "0 40px 70px -30px rgba(70,90,10,0.5)" }}>
            <svg width={150} height={150} viewBox="0 0 24 24" fill={spotInk} stroke={spotInk} strokeWidth={2.4} strokeLinejoin="round">
              <path d="M7.5 5 L18.5 12 L7.5 19 Z" />
            </svg>
          </div>
        )}
      </div>
    ),
    {
      ...SHARE_CARD_SIZE,
      fonts: [
        { name: "Inter", data: inter, weight: 500 },
        { name: "Manrope", data: manrope, weight: 800 },
      ],
      headers: { "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer" },
    },
  );
}

/** A link that is off, or never was: no picture. */
export const noCard = () => new Response(null, { status: 404, headers: { "Cache-Control": "no-store" } });
