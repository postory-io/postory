import type { ReactNode } from "react";
import type { IntlShape } from "react-intl";

interface RegisterPitchArgs {
  /** The promo code's offer, when the link carried one. */
  offer: { kind: string } | null;
  /** The plan the sign-up link named (`?plan=`). */
  plan: string | null;
  intl: IntlShape;
}

/** What sign-up offers under its heading: nothing to sell in this edition. */
export function registerPitch(args: RegisterPitchArgs): ReactNode {
  void args;
  return undefined;
}

/** Whether the new account starts with no trial to speak of: always, here. */
export function registerWithoutTrial(offer: { kind: string } | null): boolean {
  void offer;
  return true;
}

/** The sign-up button: an account, with no trial to start. */
export function registerSubmitLabel(withoutTrial: boolean, intl: IntlShape): string {
  void withoutTrial;
  return intl.formatMessage({ id: "auth.register.submit_promo", defaultMessage: "Create account" });
}
