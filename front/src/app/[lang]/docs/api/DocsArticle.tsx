"use client";

import Link from "@/components/i18n/SiteLink";
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { useIntl } from "react-intl";

import type { DocsPageKey } from "./docsRoutes";
import { useDocsNav, usePagePath } from "./DocsShell";
import { useDocsLabels } from "./useDocsLabels";

type TocItem = { id: string; text: string; depth: number };

/** A path wraps after a `/`, never inside a word ("…/preflig-ht"). */
export function breakAtSlashes(text: string) {
  return text.split("/").flatMap((part, i) => (i === 0 ? [part] : [<wbr key={i} />, "/" + part]));
}

/** The page's own h2/h3 anchors, read from what it rendered; the one in view marked. */
function OnThisPage({ articleRef }: { articleRef: RefObject<HTMLElement | null> }) {
  const intl = useIntl();
  const [items, setItems] = useState<TocItem[]>([]);
  const [active, setActive] = useState<string | null>(null);

  useEffect(() => {
    const article = articleRef.current;
    if (!article) return;
    const headings = [...article.querySelectorAll<HTMLElement>("h2[id], h3[id]")].filter(
      (h) => !h.closest("[data-toc-skip]")
    );
    // Read once after the page painted; the headings are the page's own.
    const frame = requestAnimationFrame(() =>
      setItems(headings.map((h) => ({ id: h.id, text: h.textContent ?? "", depth: h.tagName === "H3" ? 3 : 2 })))
    );
    let ticking = false;
    const onScroll = () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => {
        ticking = false;
        const passed = headings.filter((h) => h.getBoundingClientRect().top < 140);
        setActive(passed.length ? passed[passed.length - 1].id : (headings[0]?.id ?? null));
      });
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", onScroll);
    };
  }, [articleRef]);

  const label = intl.formatMessage({ id: "docs_api.toc", defaultMessage: "On this page" });
  return (
    <aside className="ad-rail">
      {items.length > 1 ? (
        <nav aria-label={label} data-testid="docs-api-toc">
          <p className="ad-nav-h">{label}</p>
          <ul>
            {items.map((item) => (
              <li key={item.id} className={item.depth === 3 ? "sub" : undefined}>
                <a href={`#${item.id}`} aria-current={item.id === active ? "location" : undefined}>
                  {breakAtSlashes(item.text)}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      ) : null}
    </aside>
  );
}

/** Previous and next page, in the sidebar's order. */
function Pager() {
  const intl = useIntl();
  const labels = useDocsLabels();
  const path = usePagePath();
  const items = useDocsNav().flatMap((group) => group.items);
  const at = items.findIndex((item) => item.href === path);
  if (at < 0) return null;
  const prev = items[at - 1];
  const next = items[at + 1];
  return (
    <nav className="ad-pager" aria-label={intl.formatMessage({ id: "docs_api.pager", defaultMessage: "More pages" })}>
      {prev ? (
        <Link href={prev.href} className="prev" rel="prev" data-testid="docs-api-prev">
          <span className="k">{intl.formatMessage({ id: "docs_api.prev", defaultMessage: "Previous" })}</span>
          <span className="t">
            <span aria-hidden="true">← </span>
            {labels.title(prev)}
          </span>
        </Link>
      ) : (
        <span />
      )}
      {next ? (
        <Link href={next.href} className="next" rel="next" data-testid="docs-api-next">
          <span className="k">{intl.formatMessage({ id: "docs_api.next", defaultMessage: "Next" })}</span>
          <span className="t">
            {labels.title(next)}
            <span aria-hidden="true"> →</span>
          </span>
        </Link>
      ) : null}
    </nav>
  );
}

/**
 * One docs page: its plain H1 (the page's name, no lede), the content, then
 * prev/next. `toc` adds the right "On this page" rail (wide screens only) —
 * for the long pages: the webhooks and errors guides, each reference group.
 */
export function DocsArticle({
  page,
  tag,
  toc = false,
  children,
}: {
  page?: DocsPageKey;
  tag?: string;
  toc?: boolean;
  children: ReactNode;
}) {
  const labels = useDocsLabels();
  const articleRef = useRef<HTMLElement>(null);
  const intl = useIntl();
  // The landing's H1 names the docs, not "Overview" (its sidebar name).
  const title =
    tag !== undefined
      ? labels.tag(tag)
      : page === undefined || page === "overview"
        ? intl.formatMessage({ id: "docs_api.overview_title", defaultMessage: "Postory API documentation" })
        : labels.page(page);
  return (
    <div className={toc ? "ad-page has-rail" : "ad-page"}>
      <article ref={articleRef} className="ad-article" data-testid="docs-api-article">
        <h1>{title}</h1>
        {children}
        <Pager />
      </article>
      {toc ? <OnThisPage articleRef={articleRef} /> : null}
    </div>
  );
}
