import analytics from "@/lib/analytics";

/**
 * The `target` property: the href as written, except an absolute URL, which is
 * cut to its origin — a post URL names the account it belongs to.
 */
export function homeCardTarget(target: string | null | undefined): string | null {
  if (!target) return null;
  if (!/^https?:\/\//i.test(target)) return target;
  try {
    return new URL(target).origin;
  } catch {
    return null;
  }
}

/**
 * `home_card_clicked{card: "attention_list", action, target}` (
 * TG-6a): a click on an attention row's action. The dashboard's other cards are
 * gone; this one kept its event and name, so the series runs on unbroken.
 * `action` is the row's key, never copy; `target` is the href, or for an
 * in-place action what it opens (a platform id).
 *
 * Click-time, so a plain `analytics.capture` — init is done by the time a human
 * clicks (`lib/analyticsReady.ts`).
 */
export function trackAttentionClick(action: string, target?: string | null): void {
  try {
    analytics.capture("home_card_clicked", { card: "attention_list", action, target: homeCardTarget(target) });
  } catch {
    /* analytics never breaks the UI — the click's own action still runs */
  }
}
