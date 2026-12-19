import { JsonLd } from "@/components/seo/JsonLd";

import { apiOperations } from "./apiDocs";
import { ApiDocsOverview } from "./ApiDocsOverview";
import { DocsArticle } from "./DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "./docsMetadata";
import { legacyHashTargets } from "./docsNav";
import { webhookEvents } from "./webhookEvents";

/**
 * `/docs/api` — the docs' landing: what the API is and where to go next. The
 * old one-page docs' fragments (`#webhooks`, `#ref-drafts`, an operation's id)
 * are sent on to their new pages from here.
 */
export const metadata = docsMetadata({
  path: "/docs/api",
  title: DOCS_TITLE,
  description:
    "Draft, schedule and publish social media posts to Instagram, LinkedIn, X, Facebook and more from scripts and AI agents: API keys, post modes, errors, limits.",
});

export default function ApiDocsRoute() {
  const targets = legacyHashTargets(apiOperations(), webhookEvents().map((event) => event.name));
  return (
    <>
      <JsonLd data={docsBreadcrumbs([])} />
      <DocsArticle page="overview">
        <ApiDocsOverview legacyTargets={targets} />
      </DocsArticle>
    </>
  );
}
