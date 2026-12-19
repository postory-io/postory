/**
 * The docs site's map from the contract: the reference's one page per contract
 * tag (never hand-listed: a new tag gets its page, link and sitemap URL by
 * itself), the sidebar in reading order (prev/next follow it), and where each
 * fragment of the old one-page `/docs/api` lands now. Server-side: it reads the
 * contract; client components take its results as props.
 */
import { apiOperations, byTag, type ApiOperation } from "./apiDocs";
import {
  GUIDE_PAGES,
  GROUP_OF,
  pageHref,
  tagHref,
  tagSlug,
  webhookEventAnchor,
  type DocsNavGroup,
} from "./docsRoutes";

export type ReferenceTag = { tag: string; slug: string; count: number };

/** The reference's pages: one per contract tag, in `byTag` order. */
export function referenceTags(operations: ApiOperation[] = apiOperations()): ReferenceTag[] {
  return byTag(operations).map(([tag, ops]) => ({ tag, slug: tagSlug(tag), count: ops.length }));
}

/** The sidebar, plain data a client component can take. */
export function docsNav(operations: ApiOperation[] = apiOperations()): DocsNavGroup[] {
  const groups: DocsNavGroup[] = (["start", "guides", "reference"] as const).map((group) => ({
    group,
    items: GUIDE_PAGES.filter((key) => GROUP_OF[key] === group).map((page) => ({ href: pageHref(page), page })),
  }));
  groups[2].items.push(...referenceTags(operations).map(({ tag }) => ({ href: tagHref(tag), tag })));
  return groups;
}

/** Every indexable docs URL path, sidebar order (the errors page is noindex). */
export function docsIndexedPaths(operations: ApiOperation[] = apiOperations()): string[] {
  return docsNav(operations)
    .flatMap((group) => group.items)
    .filter((item) => item.page !== "errors")
    .map((item) => item.href);
}

/**
 * Where each fragment of the old one-page `/docs/api` lands: the guide
 * sections, `#ref-<tag>` groups, every operation's `#<method>-<path>` and the
 * webhook events' `#event-<name>`.
 */
export function legacyHashTargets(
  operations: ApiOperation[] = apiOperations(),
  webhookEvents: string[] = []
): Record<string, string> {
  const targets: Record<string, string> = {
    quickstart: pageHref("quickstart"),
    authentication: pageHref("authentication"),
    idempotency: pageHref("idempotency"),
    modes: pageHref("post-modes"),
    errors: pageHref("errors"),
    "rate-limits": pageHref("rate-limits"),
    webhooks: pageHref("webhooks"),
    reference: pageHref("reference"),
  };
  for (const { tag } of referenceTags(operations)) targets[`ref-${tag.toLowerCase()}`] = tagHref(tag);
  for (const op of operations) targets[op.id] = `${tagHref(op.tag)}#${op.id}`;
  for (const event of webhookEvents) {
    const anchor = webhookEventAnchor(event);
    targets[anchor] = `${pageHref("webhooks")}#${anchor}`;
  }
  return targets;
}

