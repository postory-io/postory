"use client";

import Link from "@/components/i18n/SiteLink";
import { usePathname } from "@/lib/i18n/usePathname";
import { createContext, useContext, type ReactNode } from "react";
import { useIntl } from "react-intl";
import { ChevronDown } from "lucide-react";

import type { DocsNavGroup, DocsNavItem } from "./docsRoutes";
import { useDocsLabels } from "./useDocsLabels";

const NavContext = createContext<DocsNavGroup[]>([]);

/** The sidebar's pages in order — prev/next follow it. */
export function useDocsNav(): DocsNavGroup[] {
  return useContext(NavContext);
}

/** The path without a trailing slash, so `/docs/api/` is the overview. */
export function usePagePath(): string {
  const pathname = usePathname() ?? "";
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}

/** The nav entry of the page shown, if the sidebar lists it. */
export function useCurrentItem(): DocsNavItem | undefined {
  const nav = useDocsNav();
  const path = usePagePath();
  return nav.flatMap((group) => group.items).find((item) => item.href === path);
}

function NavList({ nav, current }: { nav: DocsNavGroup[]; current: string }) {
  const labels = useDocsLabels();
  return (
    <>
      {nav.map((group) => (
        <div key={group.group} className="ad-nav-group">
          <p className="ad-nav-h">{labels.group(group.group)}</p>
          <ul>
            {group.items.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  aria-current={item.href === current ? "page" : undefined}
                  data-testid="docs-api-nav-link"
                >
                  {labels.item(item)}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </>
  );
}

/**
 * The docs site's frame inside the public layout: a sidebar pinned to the
 * left edge under the site header (sticky, its own scroll), the page beside
 * it. Below 1024px the sidebar is a "Docs menu" disclosure at the top of the
 * content, naming the page shown; it closes on every navigation (keyed by
 * path).
 */
export function DocsShell({ nav, children }: { nav: DocsNavGroup[]; children: ReactNode }) {
  const intl = useIntl();
  const labels = useDocsLabels();
  const current = usePagePath();
  const here = nav.flatMap((group) => group.items).find((item) => item.href === current);
  const navLabel = intl.formatMessage({ id: "docs_api.nav_label", defaultMessage: "API documentation" });

  return (
    <NavContext.Provider value={nav}>
      <div className="ad-shell" data-testid="docs-api">
        <aside className="ad-side">
          <nav aria-label={navLabel} className="ad-nav" data-testid="docs-api-sidebar">
            <NavList nav={nav} current={current} />
          </nav>
        </aside>
        <div className="ad-content">
          <details key={current} className="ad-menu" data-testid="docs-api-menu">
            <summary>
              <span className="k">{intl.formatMessage({ id: "docs_api.menu", defaultMessage: "Docs menu" })}</span>
              {here ? <span className="here">{labels.item(here)}</span> : null}
              <ChevronDown className="chev" aria-hidden="true" />
            </summary>
            <nav aria-label={navLabel} className="ad-nav">
              <NavList nav={nav} current={current} />
            </nav>
          </details>
          {children}
        </div>
      </div>
    </NavContext.Provider>
  );
}
