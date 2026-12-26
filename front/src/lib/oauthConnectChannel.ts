/**
 * The completion channel for the OAuth connect popup.
 *
 * `window.opener` stopped being a usable contract. X, Threads and Bluesky all
 * serve their authorize pages with `Cross-Origin-Opener-Policy: same-origin`,
 * which moves the popup into a NEW browsing-context group: the opener's
 * WindowProxy detaches (so `popup.closed` reads `true` roughly a second after
 * the redirect, with the popup very much alive) and inside the popup
 * `window.opener` is `null`, so the callback page's postMessage branch never
 * runs. Product analytics, 60 days: 145 `oauth_connect_started` → 60
 * `social_account_connected`, 96 `oauth_connect_stalled{popup_closed}` at a p50
 * of ~1.0s, and `oauth_connect_completed` had not fired once in 365 days.
 *
 * A BroadcastChannel is scoped to the origin, not to the browsing-context
 * group, so COOP does not touch it. postMessage stays as a second path for the
 * cases where the opener does survive.
 *
 * The handshake is deliberately two-way. The authorization `code` is
 * single-use, so exactly one document may spend it: the popup announces, an
 * open connect modal *claims*, and only an unclaimed callback (the ordinary
 * full-page redirect, where no modal exists any more) exchanges the code
 * itself. When the popup does own the exchange it broadcasts `done` afterwards,
 * so a modal that is still on screen stops spinning over an account that is
 * already connected.
 *
 * A callback is claimable only inside the popup's wait: a frozen background
 * opener gets the queued broadcast when it wakes, long after the popup spent
 * the code itself (10-26: a re-POST of the spent X code, 400
 * state_missing, a "connect failed" toast to a connected user). So the
 * broadcast carries `sent_at`, and a late one is left to the popup's `done`.
 */
import type { IntlShape } from "react-intl";

/** One channel for every platform; the payload's `type` says which. */
export const OAUTH_CONNECT_CHANNEL = "postory-oauth-connect";

/**
 * How long a callback page waits to hear that a modal took the code.
 *
 * Only the full-page redirect pays this, and it pays it staring at the same
 * spinner it already showed. Too short and a busy opener tab loses the claim
 * and both documents spend the code; a second exchange of a spent code is the
 * failure the user reads as "connecting is broken".
 */
export const CLAIM_WAIT_MS = 1_200;

/** Oldest callback a modal still claims: a claim must land before the popup's
 *  timer, so this keeps a margin for the claim's own trip back. */
const CLAIM_MAX_AGE_MS = CLAIM_WAIT_MS - 300;

/** What a callback page broadcasts — the postMessage payload, plus `kind`. */
export interface OAuthCallbackBroadcast {
  kind: "callback";
  /** Same value as the postMessage `type`, e.g. `"x_oauth_callback"`. */
  type: string;
  /** The attempt this answers — see `markOAuthPopupOpen`. */
  nonce: string;
  /** `Date.now()` when the popup broadcast it (same machine clock as the
   *  opener); absent from popups on an older build. */
  sent_at?: number;
  [param: string]: unknown;
}

/** What a listening modal answers with: "I own this exchange, stop." */
export interface OAuthClaimBroadcast {
  kind: "claim";
  type: string;
  /** Echoed from the callback, so only the right popup stops. */
  nonce: string;
}

/** What a popup that spent the code itself announces: "it is already done." */
export interface OAuthDoneBroadcast {
  kind: "done";
  type: string;
  /** Echoed from the marker, so only the modal that started it settles; null
   *  when no marker could be written (the modal then holds null as well). */
  nonce: string | null;
  /** The account it connected; absent from a popup on an older build. */
  connection_id?: string;
}

/**
 * Where the connect modal records "a popup authorization is running".
 *
 * localStorage, because it is the one store a COOP-detached popup still shares
 * with the tab that opened it (sessionStorage is not inherited into a new
 * browsing-context group). It is only a hint: without it the callback page
 * exchanges the code itself, which is what it has always done.
 *
 * One marker per origin AND platform type (X, Threads and Bluesky never
 * overwrite each other), so only a retry — or a second tab connecting the same
 * platform — replaces it. The earlier popup then reads a nonce nobody is
 * waiting on (or none at all, once the modal cleared it) and falls back to
 * finishing the exchange itself. That is safe, and no longer silent: the popup
 * broadcasts `done` and the modal settles on it. See `broadcastOAuthDone`.
 */
const POPUP_MARKER_KEY = "postory-oauth-popup";
const markerKey = (type: string) => `${POPUP_MARKER_KEY}:${type}`;

/** Long enough for a slow sign-in, short enough that a dead marker expires. */
const POPUP_MARKER_TTL_MS = 10 * 60_000;

function randomNonce(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
}

/**
 * Called by the modal once the popup is actually open. Returns the nonce that
 * binds this attempt to its callback: the popup echoes it back, and a modal
 * accepts only its own. Without it, any tab of this origin with a connect in
 * flight would answer any broadcast — the channel is origin-wide.
 *
 * Returns `null` when the marker could not be written (private mode, storage
 * blocked). The callback then finds no marker, finishes the exchange itself and
 * broadcasts a nonce-less `done`; a modal holding `null` accepts exactly that,
 * so a storage-less browser still closes the modal instead of stalling.
 */
export function markOAuthPopupOpen(type: string): string | null {
  const nonce = randomNonce();
  try {
    localStorage.setItem(markerKey(type), JSON.stringify({ type, at: Date.now(), nonce }));
  } catch {
    return null;
  }
  return nonce;
}

/** Called by the modal as soon as the attempt settles, succeeds or is dropped. */
export function clearOAuthPopupMarker(type: string): void {
  try {
    localStorage.removeItem(markerKey(type));
  } catch {
    /* nothing to clear */
  }
}

/**
 * The nonce of a popup authorization of this type that is still in flight, or
 * `null`. Only with one is it worth a callback page waiting to be claimed
 * instead of finishing the connect itself.
 */
export function readOAuthPopupNonce(type: string): string | null {
  try {
    const raw = localStorage.getItem(markerKey(type));
    if (!raw) return null;
    const marker = JSON.parse(raw) as { type?: string; at?: number; nonce?: string };
    if (marker.type !== type || !marker.nonce) return null;
    if (Date.now() - (marker.at ?? 0) >= POPUP_MARKER_TTL_MS) return null;
    return marker.nonce;
  } catch {
    return null;
  }
}

/**
 * Announce that this document spent the code and the account is connected.
 *
 * The claim handshake only covers the case where a modal answered inside
 * `CLAIM_WAIT_MS`. When it does not — a busy opener tab, no BroadcastChannel,
 * or a marker a retry/second tab has overwritten — the popup finishes the
 * exchange itself and the modal would otherwise spin until its stall deadline
 * over an account that is already connected.
 */
export function broadcastOAuthDone(type: string, nonce: string | null, connectionId?: string): void {
  // A null nonce is not "nothing to say": it is what a popup whose opener could
  // not write the marker has, and the modal on the other side holds null too.
  const channel = openChannel();
  if (!channel) return;
  try {
    const done: OAuthDoneBroadcast = { kind: "done", type, nonce, connection_id: connectionId };
    channel.postMessage(done);
  } catch {
    /* nothing left to try — the modal falls back to its stall panel */
  }
  // Closing in the same task can drop a message that has not been dispatched.
  setTimeout(() => {
    try {
      channel.close();
    } catch {
      /* already closed */
    }
  }, 0);
}

/**
 * The origins the two halves of an OAuth popup may talk over `postMessage`.
 *
 * Our own, plus localhost ↔ 127.0.0.1 when this page is on one of them: an AT
 * Protocol localhost client must redirect to the loopback IP while the app
 * usually runs on localhost, and those are two origins. On the live site
 * loopback is whatever the visitor's machine happens to serve there.
 */
export function oauthPeerOrigins(): string[] {
  if (typeof window === "undefined") return [];
  const { origin, protocol, hostname, port } = window.location;
  if (hostname !== "localhost" && hostname !== "127.0.0.1") return [origin];
  const p = port ? `:${port}` : "";
  return [...new Set([origin, `${protocol}//localhost${p}`, `${protocol}//127.0.0.1${p}`])];
}

/** May a `postMessage` from this origin be trusted as an OAuth callback? */
export function isTrustedOAuthOrigin(origin: string): boolean {
  return oauthPeerOrigins().includes(origin);
}

function openChannel(): BroadcastChannel | null {
  if (typeof BroadcastChannel === "undefined") return null;
  try {
    return new BroadcastChannel(OAUTH_CONNECT_CHANNEL);
  } catch {
    // No channel is survivable — the caller falls back to spending the code
    // itself, which is exactly the pre-COOP full-page behaviour.
    return null;
  }
}

/**
 * Announce a finished authorization and wait to hear that a modal took it.
 *
 * Resolves `true` when an opener claimed the exchange — the caller must then
 * leave the single-use `code` alone. Resolves `false` when nobody answered:
 * that is the ordinary full-page redirect and the caller owns it.
 */
export function claimOAuthCallback(payload: OAuthCallbackBroadcast): Promise<boolean> {
  const channel = openChannel();
  if (!channel) return Promise.resolve(false);

  return new Promise<boolean>((resolve) => {
    let done = false;

    const settle = (claimed: boolean) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      channel.removeEventListener("message", onMessage);
      try {
        channel.close();
      } catch {
        /* already closed */
      }
      resolve(claimed);
    };

    function onMessage(event: MessageEvent) {
      const data = event.data as OAuthClaimBroadcast | null;
      if (data?.kind === "claim" && data.nonce === payload.nonce) settle(true);
    }

    channel.addEventListener("message", onMessage);
    // Declared here, read only by settle: no message can arrive before this line runs.
    const timer = setTimeout(() => settle(false), CLAIM_WAIT_MS);
    try {
      channel.postMessage({ ...payload, sent_at: Date.now() });
    } catch {
      settle(false);
    }
  });
}

/**
 * Listen for callback broadcasts of one message type.
 *
 * `shouldClaim` is asked first, with the payload: only a modal with THIS
 * authorization in flight may answer. The channel is origin-wide, so without
 * that check an idle always-mounted modal (the X reauth one) or a second tab
 * would race for a code that is not theirs. The claim is sent before
 * `onCallback` runs so the popup can stop as early as possible. A callback
 * older than `CLAIM_MAX_AGE_MS` (a tab that woke from the background) is
 * neither claimed nor handed on: the popup owns that exchange and its `done`
 * settles the modal.
 *
 * `onDone` hears the other outcome: a popup that finished the exchange itself.
 * It is handed every `done` of this type, so the listener must check the nonce.
 *
 * Returns an unsubscribe function.
 */
export function listenForOAuthCallback(
  type: string,
  onCallback: (data: OAuthCallbackBroadcast) => void,
  shouldClaim: (data: OAuthCallbackBroadcast) => boolean,
  onDone?: (data: OAuthDoneBroadcast) => void,
): () => void {
  const channel = openChannel();
  if (!channel) return () => {};

  const onMessage = (event: MessageEvent) => {
    const data = event.data as
      | OAuthCallbackBroadcast
      | OAuthDoneBroadcast
      | null;
    if (!data || data.type !== type) return;
    // The popup already spent the code; there is nothing to claim, only to
    // settle. The listener still filters by nonce — see `onDone`.
    if (data.kind === "done") {
      onDone?.(data);
      return;
    }
    if (data.kind !== "callback") return;
    if (typeof data.sent_at === "number" && Date.now() - data.sent_at > CLAIM_MAX_AGE_MS) return;
    if (!shouldClaim(data)) return;
    try {
      const claim: OAuthClaimBroadcast = { kind: "claim", type, nonce: data.nonce };
      channel.postMessage(claim);
    } catch {
      // The popup falls back to its own exchange after CLAIM_WAIT_MS.
    }
    onCallback(data);
  };

  channel.addEventListener("message", onMessage);
  return () => {
    channel.removeEventListener("message", onMessage);
    try {
      channel.close();
    } catch {
      /* already closed */
    }
  };
}

const escapeHtmlAttr = (value: string): string =>
  value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

/**
 * The interstitial written into the freshly opened popup.
 *
 * The redirect is a `meta http-equiv="refresh"` *inside the popup* rather than
 * a `setTimeout` in the opener. Opening a popup backgrounds the opener, and a
 * background tab's timers are throttled — on mobile they can be deferred
 * indefinitely — so an opener-driven redirect can leave the user staring at a
 * blank tab that never navigates. A meta refresh is owned by the popup itself
 * and is unaffected. `about:blank` first is still deliberate: a direct
 * `window.open(auth_url)` gets intercepted by the native app on iOS/Android.
 */
export function popupRedirectDocument(authUrl: string, label: string, intl: Pick<IntlShape, "locale" | "formatMessage">): string {
  const href = escapeHtmlAttr(authUrl);
  const title = intl.formatMessage({ id: "connectors.redirect.title", defaultMessage: "Redirecting…" });
  const line = intl.formatMessage({ id: "connectors.redirect.line", defaultMessage: "Redirecting to {network}…" }, { network: label });
  const go = intl.formatMessage({ id: "connectors.redirect.continue", defaultMessage: "Continue" });
  return (
    `<!DOCTYPE html><html lang="${escapeHtmlAttr(intl.locale)}"><head><meta charset="utf-8">` +
    `<title>${escapeHtmlAttr(title)}</title>` +
    `<meta http-equiv="refresh" content="0;url=${href}">` +
    `</head><body style="font:14px system-ui,sans-serif;padding:24px">` +
    `<p>${escapeHtmlAttr(line)}</p>` +
    `<p><a href="${href}">${escapeHtmlAttr(go)}</a></p>` +
    `</body></html>`
  );
}
