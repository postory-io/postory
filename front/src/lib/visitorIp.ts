import { headers } from "next/headers"

/**
 * The visitor's IP as a header for a server-side fetch to our own API.
 *
 * SSR reaches `back` over the container network, so without this the API's
 * per-IP limits (`middleware/rate_limit._get_real_ip`) key every visitor on the
 * front container's one address: 60 page views a minute from anyone lock
 * everyone out. nginx overwrites `X-Real-IP` with `$remote_addr` on the
 * `location /` that proxies to front (nginx.conf), so the value read here
 * cannot be forged by the visitor; forward it as-is. No header (dev, no nginx):
 * nothing is forwarded and the API falls back to the peer address as before.
 */
export async function visitorIpHeaders(): Promise<Record<string, string>> {
  const ip = (await headers()).get("x-real-ip")?.trim()
  return ip ? { "X-Real-IP": ip } : {}
}
