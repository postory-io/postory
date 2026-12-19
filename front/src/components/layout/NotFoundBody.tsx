"use client";

import Link from "next/link";
import { useContext } from "react";
import { IntlContext, createIntl } from "react-intl";

/** The 404: one line and the way home. Next draws it without the root layout too (NotFoundShell): then in English. */
export function NotFoundBody() {
  const intl = useContext(IntlContext) ?? createIntl({ locale: "en" });
  return (
    <section data-testid="not-found-page" className="flex flex-1 flex-col items-center justify-center gap-6 px-6 py-24 text-center">
      <p aria-hidden="true" className="font-display text-8xl font-black tracking-[-.06em] text-faint">404</p>
      <h1 className="font-display text-2xl font-title tracking-[-.03em]">
        {intl.formatMessage({ id: "not_found.title", defaultMessage: "Page not found" })}
      </h1>
      <Link href="/" className="text-spot-text hover:underline">
        {intl.formatMessage({ id: "not_found.home", defaultMessage: "Back to Home" })}
      </Link>
    </section>
  );
}
