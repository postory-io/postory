import type { ReactNode } from "react";
import Link from "@/components/i18n/SiteLink";

import { Logo } from "@/components/Logo";
import "@/components/auth/auth-frame.css";

/**
 * The OAuth callbacks' and the browser hand-off's page: one ruled column on
 * the page ground, the site header's logo bar on top, the status (a
 * `.pa-status-box` or a ui Card, which `.pa-cards` styles) centred under it.
 */
export function StatusFrame({ children }: { children: ReactNode }) {
  return (
    <div className="pa-status">
      <header className="pa-head">
        <div className="pa-head-in">
          <Link href="/" className="-my-2 flex items-center gap-2 py-2">
            <Logo className="text-foreground" />
          </Link>
        </div>
      </header>
      <main className="pa-status-col pa-cards">
        <div className="pa-status-body">{children}</div>
      </main>
    </div>
  );
}
