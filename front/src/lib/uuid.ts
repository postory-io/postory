/**
 * A RFC 4122 v4 UUID, everywhere — including the contexts where
 * `crypto.randomUUID` does not exist.
 *
 * `randomUUID` is secure-context only: on `http://` over a LAN IP (how the dev
 * stack is reached from a phone) it is simply undefined. The fallback therefore
 * has to mint a REAL v4, not a random-looking string: the endpoints that take
 * one of these declare `Optional[uuid.UUID]`, so anything else is a 422 and the
 * user sees the import fail for no visible reason.
 */
export function uuidV4(): string {
  const c = typeof crypto !== "undefined" ? crypto : undefined;
  if (typeof c?.randomUUID === "function") return c.randomUUID();

  const bytes = new Uint8Array(16);
  if (typeof c?.getRandomValues === "function") {
    c.getRandomValues(bytes);
  } else {
    // Last resort. Weaker entropy, but an idempotency key only has to be
    // unique among this user's in-flight requests, never unguessable.
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  // Version 4 and the RFC 4122 variant bits.
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;

  const hex: string[] = [];
  for (let i = 0; i < bytes.length; i += 1) hex.push(bytes[i].toString(16).padStart(2, "0"));
  return [
    hex.slice(0, 4).join(""),
    hex.slice(4, 6).join(""),
    hex.slice(6, 8).join(""),
    hex.slice(8, 10).join(""),
    hex.slice(10, 16).join(""),
  ].join("-");
}
