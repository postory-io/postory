"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";
import { AuthLoading } from "@/components/auth/AuthFrame";
import { AuthPanel } from "@/components/auth/AuthPanel";
import { RegisterForm } from "@/components/auth/RegisterForm";
import { registerWithoutTrial, useRegisterWords } from "@/components/auth/registerPitch";
import { PromoBanner } from "@/components/promo/PromoBanner";
import { useAuth } from "@/hooks/useAuth";
import { usePromoCode } from "@/hooks/usePromoCode";
import { useRegistrationStatus } from "@/hooks/useRegistrationStatus";
import { PUBLIC_SITE } from "@/edition/publicRoots";
import { movedIntent } from "@/lib/movedIntent";
import { analyticsReadyWithin } from "@/lib/analyticsReady";
import { rememberSignupPlan } from "@/lib/signupPlan";
import { markFullPageNavigation } from "@/services/api";

/** The longest a moved sign-up link waits for analytics before it leaves. */
const MOVED_CAPTURE_WAIT_MS = 2500;

export default function RegisterPage() {
  const intl = useIntl();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  // An old sign-up link for a product that moved to another one: a
  // signed-out visitor goes to that product there, never into Postory's goal
  // question. A signed-in user is the auth layout's to route (/login's moved
  // `next` opens the moved modal in the app).
  const ref = searchParams.get("ref");
  const next = searchParams.get("next");
  const moved = useMemo(() => movedIntent({ ref, next }), [ref, next]);
  const leaving = !!moved && !authLoading && !isAuthenticated;
  const { isRegistrationEnabled, needsOwnerCode, isLoading } = useRegistrationStatus();
  // `?promote=CODE` lands here. Capturing it now is what carries it through
  // email verification and the OAuth round trip: a code redeems at signup
  // server-side. The banner exists so a code that turns out to be dead
  // says so here rather than after the account exists.
  const promo = usePromoCode();
  // Once the email form has created the account, the success state replaces
  // the headline and its offer line: "Run your social media with AI" above
  // "Registration successful!" read as a form still to fill in.
  const [registered, setRegistered] = useState(false);

  useEffect(() => {
    if (!leaving || !moved) return;
    let cancelled = false;
    // A fresh load from an old link: product analytics init is still deferred, and a
    // capture before it is dropped. Wait for it (bounded), send by beacon so
    // the event survives the unload, then leave. Analytics never holds the
    // navigation past the bound or breaks it.
    void analyticsReadyWithin(MOVED_CAPTURE_WAIT_MS).then((ready) => {
      if (cancelled) return;
      if (ready) {
        try {
          analytics.capture(
            "moved_intent_redirected",
            { ref, next_path: moved.nextPath, product: moved.product, surface: "register" },
            { transport: "sendBeacon", send_instantly: true },
          );
        } catch {
          /* analytics never breaks the navigation */
        }
      }
      markFullPageNavigation();
      window.location.replace(moved.destination);
    });
    return () => {
      cancelled = true;
    };
  }, [leaving, moved, ref]);

  // An AI app (ChatGPT, Claude…) sent them to connect Postory: name what they came for, as /login does.
  const connecting = !!next && /^\/ai-apps\/connect(\?|$)/.test(next);
  const plan = searchParams.get("plan");
  useEffect(() => rememberSignupPlan(plan), [plan]);

  const says = useRegisterWords({
    heading: connecting
      ? intl.formatMessage({ id: "auth.register.connect_heading", defaultMessage: "Sign up to connect your AI app" })
      : intl.formatMessage({ id: "auth.register.heading", defaultMessage: "Run your social media with AI" }),
    code: promo.code,
    connecting,
    offer: promo.offer,
    plan,
  });
  const { markShown } = says;
  const open = !leaving && !isLoading && isRegistrationEnabled !== false && says.ready;
  useEffect(() => {
    if (open) markShown();
  }, [open, markShown]);

  // A closed sign-up on our site sends the visitor to sign in; a server of one's own says it is closed and why.
  useEffect(() => {
    if (moved || !PUBLIC_SITE) return;
    if (!isLoading && isRegistrationEnabled === false) {
      router.replace("/login");
    }
  }, [isLoading, isRegistrationEnabled, moved, router]);

  if (leaving || (isRegistrationEnabled === false && PUBLIC_SITE)) return null;
  if (isLoading) return <AuthLoading />;
  if (isRegistrationEnabled === false) {
    return (
      <AuthPanel
        testId="registration-closed"
        title={intl.formatMessage({ id: "auth.register.closed_heading", defaultMessage: "Registration is closed" })}
        description={intl.formatMessage({
          id: "auth.register.closed_description",
          defaultMessage: "Registration on this server is closed — ask its owner for an invite.",
        })}
      >
        <p className="pa-links">
          {intl.formatMessage({ id: "auth.register.have_account", defaultMessage: "Already have an account?" })}{" "}
          <Link href="/login">{intl.formatMessage({ id: "auth.login.sign_in", defaultMessage: "Sign in" })}</Link>
        </p>
      </AuthPanel>
    );
  }

  if (!says.ready) return <AuthLoading />;

  return (
    <AuthPanel
      title={
        registered
          ? intl.formatMessage({ id: "auth.register.success_heading", defaultMessage: "Check your email" })
          : says.heading
      }
      description={registered ? undefined : says.pitch}
    >
      <div className="space-y-4">
        {!registered && (
          <PromoBanner
            offer={promo.offer}
            isChecking={promo.isChecking}
            invalid={!!promo.error}
            onDismiss={promo.clear}
          />
        )}
        <RegisterForm
          withoutTrial={registerWithoutTrial(promo.offer)}
          submitLabel={says.submitLabel}
          needsOwnerCode={needsOwnerCode}
          onRegistered={() => setRegistered(true)}
          onEditEmail={() => setRegistered(false)}
        />
      </div>
    </AuthPanel>
  );
}
