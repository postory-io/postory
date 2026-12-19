import { clearAuthToken, markFullPageNavigation } from "@/services/api";

/** Leave stored sessions intact; avoid logout's automatic switch to /app. */
export function signInForMcp(txnId: string): void {
  clearAuthToken();
  markFullPageNavigation();
  const next = `/ai-apps/connect?txn=${encodeURIComponent(txnId)}`;
  window.location.replace(`/login?next=${encodeURIComponent(next)}`);
}
