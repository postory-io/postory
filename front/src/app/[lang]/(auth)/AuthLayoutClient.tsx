"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { usePathname } from "@/lib/i18n/usePathname";
import { useAuth } from "@/hooks/useAuth";
import { useCanAddAccount } from "@/hooks/useCanAddAccount";
import { BannedPage } from "@/components/BannedPage";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { AuthDocumentTitle } from "@/components/auth/AuthDocumentTitle";
import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { needsSignupWelcome, rememberInterruptedPage } from "@/lib/signupWelcome";
import { safeNextPath } from "@/hooks/useSafeNextPath";

/**
 * Pages that work signed in or not: the two an emailed link opens, and the one a dead reset link sends to for a
 * new one. A reset link opened where its account was signed in went to /app and never showed the form, so a
 * person who did not know the password could set none.
 */
const OPEN_TO_SIGNED_IN = ["/verify-email", "/reset-password", "/forgot-password"];

function AuthLayoutInner({ children, loop }: { children: React.ReactNode; loop?: LoopMedia }) {
  const { user, isAuthenticated, isLoading, userStatus } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // In add-account mode the user is intentionally on /login while already
  // signed in (to add another account) — skip the auto-redirect to /app.
  const canAddAccount = useCanAddAccount();
  const isAddAccountMode =
    searchParams.get("addAccount") === "1" && canAddAccount;

  useEffect(() => {
    if (
      !isLoading &&
      isAuthenticated &&
      !userStatus &&
      !isAddAccountMode &&
      !OPEN_TO_SIGNED_IN.includes(pathname)
    ) {
      // Replace, never push: a pushed hop leaves /login or /register under the
      // app in history, and Back lands there only to be bounced forward again —
      // a signed-in user could not leave.
      // A signed-in user on a feature CTA (/register?next=/calendar) still
      // gets the feature they clicked, not the dashboard.
      const next = safeNextPath(searchParams.get("next"));
      if (user && needsSignupWelcome(user)) {
        // No sign-in is submitted from here, so the server never stores this
        // next: keep it as the welcome's exit.
        if (next) rememberInterruptedPage(user, next);
        router.replace("/welcome");
      } else {
        router.replace(next ?? "/app");
      }
    }
  }, [
    isAuthenticated,
    isLoading,
    user,
    userStatus,
    isAddAccountMode,
    pathname,
    router,
    searchParams,
  ]);

  if (isLoading) {
    return <AuthFrame loading />;
  }

  // Show ban/suspend page if user is restricted (after login)
  if (userStatus) {
    return <BannedPage statusInfo={userStatus} />;
  }

  return <AuthFrame addAccount={isAddAccountMode} loop={loop}>{children}</AuthFrame>;
}

export function AuthLayoutClient({
  children,
  loop,
}: {
  children: React.ReactNode;
  /** The own server's showcase loop (`OwnServerShowcase`); none where a public site stands before sign-in. */
  loop?: LoopMedia;
}) {
  // useSearchParams requires Suspense boundary at the page tree level: its fallback is all the server sends.
  return (
    <Suspense fallback={<AuthFrame loading />}>
      <AuthDocumentTitle />
      <AuthLayoutInner loop={loop}>{children}</AuthLayoutInner>
    </Suspense>
  );
}
