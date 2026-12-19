"use client";

import { useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

// Shared across instances so one broken CDN URL isn't re-requested by every
// avatar in a long list, but time-boxed so a transient failure (offline blip,
// one 5xx) doesn't blacklist the URL for the whole session.
const AVATAR_FAILURE_TTL_MS = 5 * 60_000;
interface AvatarFailure {
  failedAt: number;
  retryOwner: symbol | null;
}

const failedAvatarUrls = new Map<string, AvatarFailure>();
const avatarSubscribers = new Map<string, Set<() => void>>();

function notifyAvatarSubscribers(avatarUrl: string) {
  avatarSubscribers.get(avatarUrl)?.forEach((notify) => notify());
}

function canAttemptAvatar(avatarUrl: string, owner: symbol): boolean {
  const failure = failedAvatarUrls.get(avatarUrl);
  if (!failure) return true;
  return failure.retryOwner === owner;
}

/**
 * X's 48x48 avatar crop, swapped for the 400x400 one at RENDER time.
 *
 * The backend now stores the upgraded variant (`x_connector_author
 * .upgrade_avatar_variant`), but every row written by the X timeline ingestion
 * before that fix holds the `_normal` thumbnail — upscaled into a 40-96px
 * avatar it is visibly blurry, and the Data page header is where it showed.
 * Rewriting it here fixes every stored row on every surface with no backfill.
 *
 * Scoped to `pbs.twimg.com` on purpose: `_normal.` is an ordinary substring and
 * a blanket replace would corrupt any other CDN's filename that happened to
 * contain it.
 */
export function upgradeXAvatarUrl(avatarUrl: string): string {
  if (!avatarUrl.includes("_normal.")) return avatarUrl;
  try {
    const host = new URL(avatarUrl).hostname.toLowerCase();
    if (host !== "pbs.twimg.com" && !host.endsWith(".twimg.com")) return avatarUrl;
  } catch {
    return avatarUrl;
  }
  return avatarUrl.replace("_normal.", "_400x400.");
}

/** Meta profile-image URLs carry their expiry as a hexadecimal `oe` value. A URL proxied
 *  through Next's optimizer (`/_next/image?url=…`, a proxied avatar) is read through to the URL it wraps. */
export function isExpiredMetaAvatarUrl(
  avatarUrl: string,
  now = Date.now(),
): boolean {
  try {
    let url = new URL(avatarUrl, "https://local.invalid");
    const wrapped = url.pathname === "/_next/image" ? url.searchParams.get("url") : null;
    if (wrapped) url = new URL(wrapped);
    const host = url.hostname.toLowerCase();
    const isMetaCdn =
      host === "cdninstagram.com" ||
      host.endsWith(".cdninstagram.com") ||
      host === "fbcdn.net" ||
      host.endsWith(".fbcdn.net") ||
      host === "fbsbx.com" ||
      host.endsWith(".fbsbx.com");
    if (!isMetaCdn) return false;

    const expires = url.searchParams.get("oe");
    if (!expires || !/^[0-9a-f]+$/i.test(expires)) return false;
    return Number.parseInt(expires, 16) * 1000 <= now;
  } catch {
    return false;
  }
}

/**
 * Fallback discs: five fixed chassis tones, each with its own fixed foreground,
 * so ONE pair works in both themes — a theme token would change under the
 * initials and drift out of contrast in one of them. The lime is the --spot
 * token itself (it and --spot-ink keep one value in both themes; the accent is
 * never copied, noPaletteLiterals.test.ts); oat is --chart-5; the three greys
 * are the light theme's --dim, --faint and --faint2. No hue outside the palette.
 *
 * Initials contrast (WCAG 2.1): lime / ink 14.23 · oat / ink 10.85 ·
 * stone / white 8.88 · slate / white 5.27 · grey / ink 5.46 — every pair
 * clears the 4.5:1 small text needs.
 */
const FALLBACK_TONES = [
  "bg-spot text-spot-ink",
  "bg-[#d4c5a9] text-[#141413]",
  "bg-[#4b4a45] text-white",
  "bg-[#6d6c66] text-white",
  "bg-[#8d8c85] text-[#141413]",
] as const;

/** Leading punctuation/space/control — `.Jules`, `"Sage"`, `@handle`. */
const LEADING_JUNK = /^[\p{P}\p{Z}\p{C}]+/u;
/** A letter or digit in any script; excludes emoji and other symbols. */
const ALPHANUMERIC = /[\p{L}\p{N}]/u;

/**
 * First one or two glyphs of a single word, by CODE POINT — `charAt` would cut
 * a surrogate pair in half and render a replacement box. A second glyph is only
 * taken when both are letters/digits: `Madison` → `MA`, but an emoji or a ZWJ
 * sequence reads better as its single leading glyph than as two fragments.
 */
function leadingGlyphs(token: string): string {
  const points = Array.from(token);
  const first = points[0];
  if (!first) return "";
  if (!ALPHANUMERIC.test(first)) return first;
  const second = points[1];
  return second && ALPHANUMERIC.test(second) ? first + second : first;
}

function initialsFromName(name: string): string {
  const words = name
    .split(/\s+/)
    .map((word) => word.replace(LEADING_JUNK, ""))
    .filter(Boolean);
  if (words.length === 0) return "";
  if (words.length === 1) return leadingGlyphs(words[0]);
  return (Array.from(words[0])[0] ?? "") + (Array.from(words[1])[0] ?? "");
}

/**
 * Initials, plus the string they came from.
 *
 * Handles collide constantly — every demo account is `demo_*`, and any two real
 * accounts sharing two leading letters render the same disc — so the display
 * name wins when there is one. The colour is keyed on whichever string actually
 * produced the initials, so the disc and its letters never disagree.
 */
export function avatarFallback(
  displayName?: string | null,
  username?: string | null,
): { initials: string; identity: string } {
  const name = (displayName ?? "").trim();
  const fromName = name ? initialsFromName(name) : "";
  if (fromName) return { initials: fromName.toUpperCase(), identity: name };

  const handle = (username ?? "").trim().replace(LEADING_JUNK, "");
  const fromHandle = handle ? leadingGlyphs(handle) : "";
  if (fromHandle) return { initials: fromHandle.toUpperCase(), identity: handle };

  return { initials: "?", identity: "" };
}

/**
 * FNV-1a over code points. Pure and stable: the same string always picks the
 * same tone, on the server and on the client alike — an index- or
 * `Math.random`-based pick would hydrate differently and throw React #418.
 */
export function avatarToneClass(identity: string): string {
  let hash = 2166136261;
  for (const char of identity) {
    hash ^= char.codePointAt(0)!;
    hash = Math.imul(hash, 16777619);
  }
  return FALLBACK_TONES[(hash >>> 0) % FALLBACK_TONES.length];
}

interface AccountAvatarProps {
  avatarUrl?: string | null;
  username?: string | null;
  /** Preferred source of the initials fallback — see `avatarFallback`. */
  displayName?: string | null;
  size?: number;
  className?: string;
  /** Do not request the image until this avatar enters the viewport. */
  deferUntilVisible?: boolean;
  /** `lazy`: the browser fetches the image as it comes near, with no initials first. */
  loading?: "lazy";
  /**
   * One glyph, smaller and clipped to the disc, for faces too small for two
   * (a 20px stack). The colour stays keyed on the same identity, so the disc
   * matches the account's two-letter one everywhere else.
   */
  singleInitial?: boolean;
  /** A network badge sits on the bottom-right: the initials stay centred, smaller on small discs. */
  badged?: boolean;
}

export function AccountAvatar({
  avatarUrl: rawAvatarUrl,
  username,
  displayName,
  size = 16,
  className,
  deferUntilVisible = false,
  loading,
  singleInitial = false,
  badged = false,
}: AccountAvatarProps) {
  // Normalised ONCE, before anything else touches it: the failure cache, the
  // subscriber map and the `<img src>` all have to agree on one key, or a
  // failed load would be recorded against a URL nothing ever requests.
  const avatarUrl = rawAvatarUrl ? upgradeXAvatarUrl(rawAvatarUrl) : rawAvatarUrl;
  const sizeStyle = { width: size, height: size, fontSize: size * 0.5 };
  const elementRef = useRef<HTMLElement | null>(null);
  const [retryOwner] = useState(() => Symbol("avatar-retry"));
  const [canLoad, setCanLoad] = useState(!deferUntilVisible);
  const [, rerender] = useState(0);

  // Cached social-CDN URLs (Instagram/Threads `oe=` expiry, X avatar hash
  // rotation, LinkedIn signed URLs) go 403/404 between backend refreshes.
  const isExpired = !!avatarUrl && isExpiredMetaAvatarUrl(avatarUrl);
  const isFailed =
    !!avatarUrl &&
    !canAttemptAvatar(avatarUrl, retryOwner);

  useEffect(() => {
    if (!avatarUrl) return;
    const subscribers = avatarSubscribers.get(avatarUrl) ?? new Set();
    const notify = () => rerender((revision) => revision + 1);
    subscribers.add(notify);
    avatarSubscribers.set(avatarUrl, subscribers);
    return () => {
      subscribers.delete(notify);
      if (subscribers.size === 0) avatarSubscribers.delete(avatarUrl);
      const failure = failedAvatarUrls.get(avatarUrl);
      if (failure?.retryOwner === retryOwner) {
        failure.retryOwner = null;
        failure.failedAt = Date.now();
        notifyAvatarSubscribers(avatarUrl);
      }
    };
  }, [avatarUrl, retryOwner]);

  // Only one mounted instance retries a failed URL when the TTL expires. The
  // result is broadcast to the other instances, avoiding a request burst while
  // still recovering without a remount or full-page reload.
  useEffect(() => {
    if (!avatarUrl) return;
    const failure = failedAvatarUrls.get(avatarUrl);
    if (!failure || failure.retryOwner) return;
    const remaining = Math.max(
      0,
      failure.failedAt + AVATAR_FAILURE_TTL_MS - Date.now(),
    );
    const timer = window.setTimeout(() => {
      const current = failedAvatarUrls.get(avatarUrl);
      if (!current || current.retryOwner) return;
      current.retryOwner = retryOwner;
      rerender((revision) => revision + 1);
    }, remaining);
    return () => window.clearTimeout(timer);
  }, [avatarUrl, isFailed, retryOwner]);

  useEffect(() => {
    if (
      !deferUntilVisible ||
      !avatarUrl ||
      isExpired ||
      isFailed ||
      canLoad
    ) {
      return;
    }

    const element = elementRef.current;
    if (!element || typeof IntersectionObserver === "undefined") {
      const timer = window.setTimeout(() => setCanLoad(true), 0);
      return () => window.clearTimeout(timer);
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setCanLoad(true);
          observer.disconnect();
        }
      },
      { rootMargin: "48px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [avatarUrl, canLoad, deferUntilVisible, isExpired, isFailed]);

  if (
    avatarUrl &&
    !isExpired &&
    !isFailed &&
    (!deferUntilVisible || canLoad)
  ) {
    const markFailed = () => {
      failedAvatarUrls.set(avatarUrl, {
        failedAt: Date.now(),
        retryOwner: null,
      });
      notifyAvatarSubscribers(avatarUrl);
    };
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        ref={(element) => {
          elementRef.current = element;
          // A server-rendered page can fail the URL before React attaches
          // onError, so the event is gone: read the element at mount too
          // (finished with no pixels = broken). A deferred lazy image is not
          // complete yet. The subscriber effect has not run at hydration, so
          // this instance re-renders itself to show the initials.
          if (element && element.complete && element.naturalWidth === 0) {
            markFailed();
            rerender((revision) => revision + 1);
          }
        }}
        src={avatarUrl}
        alt=""
        loading={deferUntilVisible ? "lazy" : (loading ?? "eager")}
        decoding="async"
        referrerPolicy="no-referrer"
        className={cn("rounded-full shrink-0 object-cover", className)}
        style={sizeStyle}
        onLoad={() => {
          if (!failedAvatarUrls.delete(avatarUrl)) return;
          notifyAvatarSubscribers(avatarUrl);
        }}
        onError={markFailed}
      />
    );
  }

  const { initials, identity } = avatarFallback(displayName, username);
  const glyphs = singleInitial ? (Array.from(initials)[0] ?? "") : initials;
  // Initials stay centred in the disc. Two glyphs take 40%, one 45%; beside a network
  // badge on its corner two glyphs shrink instead of moving — most on 25-34px discs, whose badge is largest.
  const twoGlyphs = !singleInitial && glyphs.length >= 2;
  const fontRatio = !twoGlyphs ? 0.45 : !badged ? 0.4 : size <= 24 ? 0.34 : size <= 34 ? 0.3 : 0.38;
  const fallbackStyle = { ...sizeStyle, fontSize: Math.round(size * fontRatio) };

  return (
    <span
      ref={(element) => {
        elementRef.current = element;
      }}
      className={cn(
        "inline-flex items-center justify-center rounded-full shrink-0 font-medium leading-none",
        singleInitial && "overflow-hidden",
        avatarToneClass(identity),
        className,
      )}
      style={fallbackStyle}
    >
      {glyphs}
    </span>
  );
}
