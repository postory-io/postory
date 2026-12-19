/** No product analytics here: there is nothing to wait for and nowhere to send. */
export function analyticsReadyWithin(_ms: number): Promise<boolean> {
  return Promise.resolve(false);
}

export function whenAnalyticsReady(_send: () => void): void {}

export function captureWhenReady(_event: string, _properties?: Record<string, unknown>): void {}

export function identifyWhenReady(_id: string, _properties?: Record<string, unknown>): void {}

export function resetWhenReady(): void {}

export function flushPendingCaptures(): void {}
