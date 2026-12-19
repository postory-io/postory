"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { useAuth } from "@/hooks/useAuth";
import { needsSignupWelcome } from "@/lib/signupWelcome";

/**
 * The one hold for a page whose every read refuses an unverified email (401
 * 'Email not verified', get_current_active_user): while `appliesHere`, an
 * unverified user gets `true` (mount no page, so nothing fetches) and is sent
 * to /app, whose attention strip carries the verify row. A pending welcome is
 * left to useSignupWelcomeGate, so the two never race to replace the URL.
 * Used by the (protected) and /settings layouts.
 */
export function useVerificationHold(appliesHere: boolean): boolean {
  const router = useRouter();
  const { user, isAuthenticated, isLoading } = useAuth();
  const held = appliesHere && !isLoading && isAuthenticated && user?.is_email_verified === false;
  const sendHome = held && !needsSignupWelcome(user);
  useEffect(() => {
    if (sendHome) router.replace("/app");
  }, [sendHome, router]);
  return held;
}
