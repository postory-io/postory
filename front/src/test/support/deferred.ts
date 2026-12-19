/**
 * A promise you resolve from the outside.
 *
 * The only sane way to assert on concurrency (`MAX_CONCURRENT = 3` in the media
 * upload hooks), queue ordering, or "the second call must not start until the
 * first settles" — a fake that returns an already-resolved promise cannot
 * express "in flight".
 */
export interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T | PromiseLike<T>) => void;
  reject: (reason?: unknown) => void;
  /** True once resolve() or reject() has been called. */
  readonly settled: boolean;
}

export function deferred<T = void>(): Deferred<T> {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  let settled = false;
  const promise = new Promise<T>((res, rej) => {
    resolve = (value) => {
      settled = true;
      res(value);
    };
    reject = (reason) => {
      settled = true;
      rej(reason);
    };
  });
  return {
    promise,
    resolve,
    reject,
    get settled() {
      return settled;
    },
  };
}

/**
 * A pool of deferreds keyed by call order — `d.at(0)` is the first call.
 * Handy for "three uploads started, settle the second one first".
 */
export function deferredQueue<T = void>() {
  const items: Deferred<T>[] = [];
  return {
    /** Call this from the fake; returns a fresh pending promise each time. */
    next(): Promise<T> {
      const d = deferred<T>();
      items.push(d);
      return d.promise;
    },
    at(index: number): Deferred<T> {
      const d = items[index];
      if (!d) throw new Error(`deferredQueue: no call at index ${index} (have ${items.length})`);
      return d;
    },
    get length() {
      return items.length;
    },
  };
}
