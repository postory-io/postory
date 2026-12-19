/**
 * Browser APIs jsdom does not implement (or implements by throwing).
 *
 * Everything here returns a handle with the spies on it and registers its own
 * restore, so a leaked stub can't poison the next test.
 */
import { vi, type Mock } from "vitest";

const restorers: (() => void)[] = [];

/** Called by setup.ts's afterEach. Never call from a test. */
export function restoreBrowserFakes(): void {
  while (restorers.length) restorers.pop()?.();
}

function onRestore(fn: () => void): void {
  restorers.push(fn);
}

/* ------------------------------------------------------------------ *
 * window.location
 * ------------------------------------------------------------------ */

export interface LocationStub {
  assign: Mock;
  replace: Mock;
  reload: Mock;
  href: string;
  origin: string;
  pathname: string;
  search: string;
  hash: string;
}

/**
 * jsdom throws "Not implemented: navigation" on any real navigation, so every
 * component that calls `window.location.assign(...)` — LoginForm, the protected
 * layout, SubscriptionSettings, TopUpBalanceDialog — needs this.
 *
 * `window.location` is non-configurable, hence the defineProperty dance.
 */
export function stubLocation(initialHref = "http://localhost:3000/"): LocationStub {
  const original = window.location;
  const url = new URL(initialHref);
  const stub: LocationStub = {
    assign: vi.fn(),
    replace: vi.fn(),
    reload: vi.fn(),
    href: url.href,
    origin: url.origin,
    pathname: url.pathname,
    search: url.search,
    hash: url.hash,
  };
  Object.defineProperty(window, "location", { value: stub, writable: true, configurable: true });
  onRestore(() => {
    Object.defineProperty(window, "location", { value: original, writable: true, configurable: true });
  });
  return stub;
}

/* ------------------------------------------------------------------ *
 * window.open + the OAuth popup handshake
 * ------------------------------------------------------------------ */

export interface FakePopup {
  closed: boolean;
  location: { href: string };
  document: { write: Mock; close: Mock };
  close: () => void;
  focus: Mock;
}

export function stubWindowOpen() {
  const calls: [string, string][] = [];
  const popup: FakePopup = {
    closed: false,
    location: { href: "" },
    document: { write: vi.fn(), close: vi.fn() },
    focus: vi.fn(),
    close() {
      // Flipping `closed` is what drives PlatformConnectModal's 500 ms watcher.
      popup.closed = true;
    },
  };
  const original = window.open;
  window.open = vi.fn((url?: string | URL, target?: string) => {
    calls.push([String(url ?? ""), String(target ?? "")]);
    return popup as unknown as Window;
  }) as typeof window.open;
  onRestore(() => {
    window.open = original;
  });
  return { popup, calls };
}

/** The `postMessage` an OAuth callback window sends back to the opener. */
export function postCallbackMessage(
  type: string,
  data: Record<string, unknown> = {},
  origin = window.location.origin,
): void {
  window.dispatchEvent(new MessageEvent("message", { data: { type, ...data }, origin }));
}

/* ------------------------------------------------------------------ *
 * Form submission (jsdom: "Not implemented: HTMLFormElement.prototype.submit")
 * ------------------------------------------------------------------ */

export interface SubmittedForm {
  /** The resolved `form.action`. */
  action: string;
  /** `form.method` — lower-case, as the DOM reports it. */
  method: string;
  /** Every named control, in document order (repeated names kept). */
  fields: [string, string][];
  /** Whether the form was in the document when submitted. */
  connected: boolean;
}

/**
 * Records every `form.submit()` instead of letting jsdom refuse it — the OAuth
 * form launch (`lib/oauthLaunch`). Submitted forms are removed on restore.
 */
export function stubFormSubmit() {
  const submitted: SubmittedForm[] = [];
  const forms: HTMLFormElement[] = [];
  const spy = vi
    .spyOn(HTMLFormElement.prototype, "submit")
    .mockImplementation(function (this: HTMLFormElement) {
      forms.push(this);
      submitted.push({
        action: this.action,
        method: this.method,
        fields: [...new FormData(this).entries()].map(([name, value]) => [name, String(value)]),
        connected: this.isConnected,
      });
    });
  onRestore(() => {
    spy.mockRestore();
    forms.forEach((form) => form.remove());
  });
  return { submitted, spy };
}

/* ------------------------------------------------------------------ *
 * Clipboard
 * ------------------------------------------------------------------ */

export function stubClipboard() {
  const writeText = vi.fn(async () => {});
  const readText = vi.fn(async () => "");
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText, readText },
    configurable: true,
  });
  onRestore(() => {
    if (original) Object.defineProperty(navigator, "clipboard", original);
    else delete (navigator as { clipboard?: unknown }).clipboard;
  });
  return { writeText, readText };
}

/** Remove `navigator.clipboard` entirely, forcing the execCommand fallback. */
export function removeClipboard() {
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
  const execCommand = vi.fn(() => true);
  (document as unknown as { execCommand: unknown }).execCommand = execCommand;
  onRestore(() => {
    if (original) Object.defineProperty(navigator, "clipboard", original);
  });
  return { execCommand };
}

/* ------------------------------------------------------------------ *
 * Observers — setup.ts installs inert no-ops; these are drivable.
 * ------------------------------------------------------------------ */

export interface ControllableObservers {
  /** Fire every ResizeObserver callback watching `el` (or all of them). */
  flushResize: (el?: Element, rect?: Partial<DOMRectReadOnly>) => void;
  /** Fire every MutationObserver callback with the given records. */
  flushMutations: (records?: MutationRecord[]) => void;
  restore: () => void;
}

export function installControllableObservers(): ControllableObservers {
  type ResizeEntry = { cb: ResizeObserverCallback; targets: Element[]; instance: ResizeObserver };
  const resizes: ResizeEntry[] = [];
  const mutations: { cb: MutationCallback; instance: MutationObserver }[] = [];

  const originalResize = globalThis.ResizeObserver;
  const originalMutation = globalThis.MutationObserver;

  class FakeResizeObserver {
    constructor(private cb: ResizeObserverCallback) {
      resizes.push({ cb, targets: [], instance: this as unknown as ResizeObserver });
    }
    observe(el: Element) {
      resizes.find((r) => r.cb === this.cb)?.targets.push(el);
    }
    unobserve(el: Element) {
      const entry = resizes.find((r) => r.cb === this.cb);
      if (entry) entry.targets = entry.targets.filter((t) => t !== el);
    }
    disconnect() {
      const entry = resizes.find((r) => r.cb === this.cb);
      if (entry) entry.targets = [];
    }
  }

  class FakeMutationObserver {
    constructor(private cb: MutationCallback) {
      mutations.push({ cb, instance: this as unknown as MutationObserver });
    }
    observe() {}
    disconnect() {}
    takeRecords(): MutationRecord[] {
      return [];
    }
  }

  globalThis.ResizeObserver = FakeResizeObserver as unknown as typeof ResizeObserver;
  globalThis.MutationObserver = FakeMutationObserver as unknown as typeof MutationObserver;

  const restore = () => {
    globalThis.ResizeObserver = originalResize;
    globalThis.MutationObserver = originalMutation;
  };
  onRestore(restore);

  return {
    flushResize(el, rect = {}) {
      const box = { width: 0, height: 0, top: 0, left: 0, right: 0, bottom: 0, x: 0, y: 0, ...rect };
      for (const entry of resizes) {
        const targets = el ? entry.targets.filter((t) => t === el) : entry.targets;
        if (!targets.length) continue;
        entry.cb(
          targets.map((target) => ({
            target,
            contentRect: box as DOMRectReadOnly,
            borderBoxSize: [],
            contentBoxSize: [],
            devicePixelContentBoxSize: [],
          })) as unknown as ResizeObserverEntry[],
          entry.instance,
        );
      }
    },
    flushMutations(records = []) {
      for (const entry of mutations) entry.cb(records, entry.instance);
    },
    restore,
  };
}

export interface ControllableIntersectionObserver {
  trigger: (isIntersecting: boolean) => void;
  disconnected: boolean;
  restore: () => void;
}

/** Drives SparkBorder's pause-when-offscreen and the sidebar's infinite scroll. */
export function controllableIntersectionObserver(): ControllableIntersectionObserver {
  const entries: { cb: IntersectionObserverCallback; targets: Element[]; instance: IntersectionObserver }[] = [];
  const original = globalThis.IntersectionObserver;
  const state = { disconnected: false };

  class FakeIntersectionObserver {
    root = null;
    rootMargin = "";
    thresholds: number[] = [];
    constructor(private cb: IntersectionObserverCallback) {
      entries.push({ cb, targets: [], instance: this as unknown as IntersectionObserver });
    }
    observe(el: Element) {
      entries.find((e) => e.cb === this.cb)?.targets.push(el);
    }
    unobserve() {}
    disconnect() {
      state.disconnected = true;
    }
    takeRecords(): IntersectionObserverEntry[] {
      return [];
    }
  }

  globalThis.IntersectionObserver = FakeIntersectionObserver as unknown as typeof IntersectionObserver;
  const restore = () => {
    globalThis.IntersectionObserver = original;
  };
  onRestore(restore);

  return {
    trigger(isIntersecting: boolean) {
      for (const entry of entries) {
        entry.cb(
          entry.targets.map((target) => ({
            target,
            isIntersecting,
            intersectionRatio: isIntersecting ? 1 : 0,
          })) as unknown as IntersectionObserverEntry[],
          entry.instance,
        );
      }
    },
    get disconnected() {
      return state.disconnected;
    },
    restore,
  };
}

/** A drivable requestAnimationFrame — jsdom's fires on a real timer. */
export function installFakeRaf() {
  const callbacks: FrameRequestCallback[] = [];
  const originalRaf = globalThis.requestAnimationFrame;
  const originalCancel = globalThis.cancelAnimationFrame;
  globalThis.requestAnimationFrame = ((cb: FrameRequestCallback) => {
    callbacks.push(cb);
    return callbacks.length;
  }) as typeof requestAnimationFrame;
  globalThis.cancelAnimationFrame = (() => {}) as typeof cancelAnimationFrame;
  const restore = () => {
    globalThis.requestAnimationFrame = originalRaf;
    globalThis.cancelAnimationFrame = originalCancel;
  };
  onRestore(restore);
  return {
    /** Run every queued frame callback once. */
    flushRaf(time = 0) {
      const queued = callbacks.splice(0, callbacks.length);
      for (const cb of queued) cb(time);
    },
    restore,
  };
}

/**
 * A scroll container without layout. jsdom reports 0 for every box, so any
 * stick-to-bottom / overflow logic must be driven through an object like this.
 */
export function makeScrollEl({
  scrollHeight = 1000,
  clientHeight = 400,
  scrollTop = 0,
}: { scrollHeight?: number; clientHeight?: number; scrollTop?: number } = {}) {
  const el = {
    scrollHeight,
    clientHeight,
    scrollTop,
    scrollTo: vi.fn((options: ScrollToOptions | number) => {
      el.scrollTop = typeof options === "number" ? options : (options.top ?? el.scrollTop);
    }),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  };
  return el;
}
