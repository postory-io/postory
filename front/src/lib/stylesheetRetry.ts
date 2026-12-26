import { NETWORK_RETRY_DELAYS_MS, reportFetchNetworkFailure } from "@/services/apiRetry";

/**
 * A page's stylesheet the network lost, asked for again.
 *
 * Next preloads the next page's stylesheets when its link is prefetched. A preload that failed is handed to the
 * `<link rel="stylesheet">` that later needs it, so the sheet is lost even with the network back; React shows the
 * page without it and never asks again.
 *
 * The copy goes right after the lost link, in the same place of the cascade, and carries no `data-precedence`,
 * so React does not count it among its own.
 */
// The first at once: the network is usually back, only the preload is spent.
const REPLAY_DELAYS_MS = [0, ...NETWORK_RETRY_DELAYS_MS];

function lostStylesheet(target: unknown): HTMLLinkElement | null {
  if (!(target instanceof HTMLLinkElement) || target.rel !== "stylesheet") return null;
  const { origin, pathname } = new URL(target.href, window.location.href);
  return origin === window.location.origin && pathname.startsWith("/_next/static/") ? target : null;
}

function loadCopy(lost: HTMLLinkElement): Promise<boolean> {
  return new Promise((resolve) => {
    const copy = document.createElement("link");
    copy.rel = "stylesheet";
    copy.href = lost.href;
    copy.dataset.retry = "";
    copy.onload = () => resolve(true);
    copy.onerror = () => {
      copy.remove();
      resolve(false);
    };
    lost.after(copy);
  });
}

async function loadAgain(lost: HTMLLinkElement): Promise<void> {
  const startedAt = performance.now();
  for (const delay of REPLAY_DELAYS_MS) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    if (!lost.isConnected || (await loadCopy(lost))) return;
  }
  reportFetchNetworkFailure(new URL(lost.href).pathname, "GET", new TypeError("Stylesheet failed to load"), startedAt, {
    error_origin: "stylesheet",
  });
}

/** Listens for the page's life; call before product analytics' init, which hooks `unhandledrejection` after it. */
export function watchLostStylesheets(): () => void {
  // A resource's `error` does not bubble: only a capturing listener hears it.
  const onError = (event: Event) => {
    const lost = lostStylesheet(event.target);
    if (lost && !("retry" in lost.dataset)) void loadAgain(lost);
  };
  // React leaves the same failure as an unhandled rejection whose reason is the bare Event ("captured as exception
  // with keys: isTrusted"): it names no file, and the sheet is being asked for again above.
  const onRejection = (event: PromiseRejectionEvent) => {
    if (!(event.reason instanceof Event) || !lostStylesheet(event.reason.target)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  window.addEventListener("error", onError, true);
  window.addEventListener("unhandledrejection", onRejection);
  return () => {
    window.removeEventListener("error", onError, true);
    window.removeEventListener("unhandledrejection", onRejection);
  };
}
