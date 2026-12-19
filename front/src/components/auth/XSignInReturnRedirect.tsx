"use client";

import { useRouter } from "next/navigation";
import { usePathname } from "@/lib/i18n/usePathname";
import { useEffect } from "react";

import {
  isSignedInAlready,
  isXSignInLaunch,
  X_SIGNIN_RETURN_WINDOW_MS,
} from "@/components/auth/useXSignInReturn";
import { clearSameTabLaunch, peekSameTabLaunch } from "@/services/connectors";

/** Pages that read the marker themselves (or are mid sign-in): never redirected. */
const OWN_PATHS = ["/register", "/login", "/auth"];

const isOwnPath = (pathname: string) =>
  OWN_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`));

/**
 * Back from x.com can land on the page the visitor opened /register from (iOS
 * Safari: the blog article, ~9 of 22 iOS X sign-up Backs),
 * never on /register, so `useXSignInReturn` never reads the same-tab marker and
 * the return help (sign in to X first, Google, email) is never shown. The
 * marker sits in this tab's sessionStorage on any page: when an X sign-in's
 * marker is still fresh on a page that is not the sign-in's own, send the
 * visitor back to it — its hook takes the marker, reports the one stall and
 * opens the panel. Renders nothing; the marker is peeked, never taken.
 */
export function XSignInReturnRedirect() {
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    const check = () => {
      if (isOwnPath(window.location.pathname)) return;
      const marker = peekSameTabLaunch(isXSignInLaunch);
      if (!marker) return;
      // Signed in: the sign-in finished, and nothing is left to send them back for.
      if (isSignedInAlready()) {
        clearSameTabLaunch();
        return;
      }
      const elapsedMs = Date.now() - marker.startedAt;
      if (elapsedMs < 0 || elapsedMs > X_SIGNIN_RETURN_WINDOW_MS) return;
      router.replace(marker.entryPoint === "x_login" ? "/login" : "/register");
    };
    check();
    window.addEventListener("pageshow", check);
    return () => window.removeEventListener("pageshow", check);
  }, [pathname, router]);

  return null;
}
