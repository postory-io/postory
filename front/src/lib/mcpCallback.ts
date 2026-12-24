/** The two apps that take the code on a scheme of their own (`NATIVE_CALLBACKS`, back/app/mcp/oauth_policy.py). */
const NATIVE_CALLBACKS = ["cursor://anysphere.cursor-mcp/oauth/callback", "grokbot://mcp/oauth/callback"];

/** The answer goes to an app of its own scheme: the browser hands it over and this page stays. */
export function isNativeCallback(url: string): boolean {
  return NATIVE_CALLBACKS.includes(url.split("?")[0]);
}

/** Defense in depth: never navigate to an executable OAuth callback. */
export function safeMcpCallback(value: unknown): string | null {
  if (typeof value !== "string" || !value || value.length > 8192) return null;
  if (/[\u0000-\u0020\u007f\\#]/.test(value)) return null;
  if (isNativeCallback(value)) return value;
  try {
    const url = new URL(value);
    const rawAuthority = /^[a-z]+:\/\/([^/?]*)/i.exec(value)?.[1];
    if (!rawAuthority || rawAuthority.includes("@")) return null;
    if (!url.hostname || url.username || url.password) return null;
    if (url.protocol === "https:") return value;
    // Raw authority excludes numeric aliases that WHATWG silently normalizes.
    const authority = /^http:\/\/([^/?:]+|\[::1\])(?::([1-9][0-9]{0,4}))?(?:[/?]|$)/i.exec(value);
    if (url.protocol !== "http:" || !authority) return null;
    if (!["localhost", "127.0.0.1", "[::1]"].includes(authority[1].toLowerCase())) return null;
    if (authority[2] && Number(authority[2]) > 65535) return null;
    return value;
  } catch {
    return null;
  }
}
