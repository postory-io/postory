import Link from "next/link";
import type { ReactNode } from "react";

/** The docs a key's reader needs: how to call with it, and what each permission allows. */
export const API_DOCS_QUICKSTART = "/docs/api/quickstart";
export const API_DOCS_SCOPES = "/docs/api/authentication#scopes";

/** A docs link from a settings card: a new tab, so the key on screen is not lost. */
export function DocsLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} target="_blank" rel="noopener noreferrer" className="font-medium text-spot-text underline underline-offset-2">
      {children}
    </Link>
  );
}
