import { useIntl, type IntlShape } from "react-intl";

interface RegisterWordsArgs {
  /** The page's own heading. */
  heading: string;
  /** The promo code in play, judged yet or not. */
  code: string | null;
  /** An AI app sent them here to connect: the heading names that. */
  connecting: boolean;
  /** The promo code's offer, when the link carried one. */
  offer: { kind: string } | null;
  /** The plan the sign-up link named (`?plan=`). */
  plan: string | null;
}

/** What sign-up says: the page's heading and its button, with nothing to sell in this edition. */
export function useRegisterWords({ heading }: RegisterWordsArgs) {
  const intl = useIntl();
  return { heading, pitch: undefined, submitLabel: registerSubmitLabel(true, intl), ready: true, markShown };
}

/** Nothing counts who saw it, here. */
function markShown() {}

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
