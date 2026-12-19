import type { ReactNode } from "react";

import { Logo } from "@/components/Logo";
import { ThemeToggle } from "@/components/ThemeToggle";

/** The frame of a page outside the app: the API docs, a page that is not there. */
export function MainLayout({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={className ? `pf-site ${className}` : "pf-site"}>
      <div className="pf-frame flex min-h-screen flex-col">
        <header className="flex h-14 items-center justify-between border-b border-border px-4 sm:px-6">
          <Logo />
          <ThemeToggle />
        </header>
        <main className="flex flex-1 flex-col">{children}</main>
      </div>
    </div>
  );
}
