import type { ReactNode } from "react";

/** No product analytics here: no client to start and no consent to ask for. */
export function AnalyticsProvider({ children }: { children: ReactNode }) {
  return <>{children}</>;
}
