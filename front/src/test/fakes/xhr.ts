/**
 * An `XMLHttpRequest` double.
 *
 * Both upload pipelines (post media, support media) use XHR rather than fetch —
 * that is the ONLY way to get upload progress — so MSW never sees them. This
 * records what was sent and lets the test drive progress, success and failure.
 */
import { vi, type Mock } from "vitest";

export interface RecordedXhr {
  method: string;
  url: string;
  headers: Record<string, string>;
  body: unknown;
  /** Fire `upload.onprogress` / the progress listener. */
  emitProgress: (loaded: number, total: number) => void;
  /** Complete with `status` and an optional response body. */
  succeed: (status?: number, response?: unknown) => void;
  /** Fail at the network level (no status). */
  fail: () => void;
  /** Abort — a user cancelling an upload. */
  abortFromServer: () => void;
  abort: Mock;
}

export interface XhrFake {
  /** Every XHR opened, in order. */
  requests: RecordedXhr[];
  /** The most recent one — the common case. */
  last: () => RecordedXhr;
  restore: () => void;
}

export function installFakeXhr(): XhrFake {
  const requests: RecordedXhr[] = [];

  class FakeXMLHttpRequest {
    static readonly UNSENT = 0;
    static readonly DONE = 4;
    readyState = 0;
    status = 0;
    responseText = "";
    response: unknown = "";
    upload = { onprogress: null as ((e: ProgressEvent) => void) | null, addEventListener: vi.fn() };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    onreadystatechange: (() => void) | null = null;

    private method = "";
    private url = "";
    private headers: Record<string, string> = {};
    private listeners: Record<string, ((e: unknown) => void)[]> = {};

    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }

    setRequestHeader(key: string, value: string) {
      this.headers[key] = value;
    }

    addEventListener(type: string, cb: (e: unknown) => void) {
      (this.listeners[type] ??= []).push(cb);
    }

    removeEventListener(type: string, cb: (e: unknown) => void) {
      this.listeners[type] = (this.listeners[type] ?? []).filter((f) => f !== cb);
    }

    abort = vi.fn(() => {
      this.readyState = 4;
      this.emit("abort", {});
      this.onabort?.();
    });

    send(body?: unknown) {
      // Arrow functions capture `this` lexically — no aliasing needed.
      requests.push({
        method: this.method,
        url: this.url,
        headers: { ...this.headers },
        body,
        abort: this.abort,
        emitProgress: (loaded: number, total: number) => {
          const event = { loaded, total, lengthComputable: true } as ProgressEvent;
          this.upload.onprogress?.(event);
          this.emit("progress", event);
          for (const call of this.upload.addEventListener.mock.calls) {
            if (call[0] === "progress") (call[1] as (e: ProgressEvent) => void)(event);
          }
        },
        succeed: (status = 200, response: unknown = "") => {
          this.status = status;
          this.readyState = 4;
          this.response = response;
          this.responseText = typeof response === "string" ? response : JSON.stringify(response);
          this.onreadystatechange?.();
          this.emit("load", {});
          this.onload?.();
        },
        fail: () => {
          this.status = 0;
          this.readyState = 4;
          this.onreadystatechange?.();
          this.emit("error", {});
          this.onerror?.();
        },
        abortFromServer: () => {
          this.abort();
        },
      });
    }

    private emit(type: string, event: unknown) {
      for (const cb of this.listeners[type] ?? []) cb(event);
    }
  }

  const original = globalThis.XMLHttpRequest;
  vi.stubGlobal("XMLHttpRequest", FakeXMLHttpRequest);

  return {
    requests,
    last() {
      const req = requests.at(-1);
      if (!req) throw new Error("installFakeXhr: no XHR was sent");
      return req;
    },
    restore() {
      globalThis.XMLHttpRequest = original;
    },
  };
}

/** §25 spells it `fakeXhr()`. */
export const fakeXhr = installFakeXhr;
