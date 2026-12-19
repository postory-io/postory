interface ServerEvent {
  distinctId: string;
  event: string;
  properties?: Record<string, unknown>;
}

/** No product analytics here: nothing to send a server error to. */
export function analyticsConfigured(): boolean {
  return false;
}

/** No product analytics here: a server error is already in the log (lib/reportServerError.ts). */
export function getAnalyticsClient() {
  return {
    capture(_event: ServerEvent): void {},
    captureException(_error: unknown, _distinctId?: string, _properties?: Record<string, unknown>): void {},
    flush(): Promise<void> {
      return Promise.resolve();
    },
  };
}
