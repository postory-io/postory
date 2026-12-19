"use client";

import { MCP_GUIDE_HREF } from "@/components/mcp/guide";
import Link from "@/components/i18n/SiteLink";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useIntl } from "react-intl";

import { API_BASE_URL } from "./apiExamples";
import { DocsSection } from "./DocsSection";
import { pageHref, type DocsPageKey } from "./docsRoutes";
import { useDocsLabels } from "./useDocsLabels";

const OPENAPI_PATH = "/api/v1/openapi.json";
const KEYS_PAGE = "/settings/api-keys";

/**
 * The old one-page `/docs/api` linked its sections by fragment (`#webhooks`,
 * `#ref-drafts`, `#post-api-v1-posts`); a browser never sends the fragment, so
 * the page itself sends an old link on to the section's new page.
 */
function LegacyHashRedirect({ targets }: { targets: Record<string, string> }) {
  const router = useRouter();
  useEffect(() => {
    const follow = () => {
      const hash = decodeURIComponent(window.location.hash.slice(1));
      const target = hash ? targets[hash] : undefined;
      if (target) router.replace(target);
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, [router, targets]);
  return null;
}

/** `/docs/api`: what the API is, in a few lines, and where to go next. */
export function ApiDocsOverview({ legacyTargets }: { legacyTargets: Record<string, string> }) {
  const intl = useIntl();
  const labels = useDocsLabels();
  const cards: { page: DocsPageKey; line: string }[] = [
    { page: "quickstart", line: intl.formatMessage({ id: "docs_api.card_quickstart", defaultMessage: "A key, your first calls and your first draft, in a few minutes." }) },
    { page: "authentication", line: intl.formatMessage({ id: "docs_api.card_auth", defaultMessage: "The Bearer header, what a key may do, rotating and revoking." }) },
    { page: "post-modes", line: intl.formatMessage({ id: "docs_api.card_modes", defaultMessage: "Draft, schedule, queue or publish a post in one call." }) },
    { page: "webhooks", line: intl.formatMessage({ id: "docs_api.card_webhooks", defaultMessage: "Signed events when a post is published or fails, a reply arrives or a data refresh ends." }) },
    { page: "reference", line: intl.formatMessage({ id: "docs_api.card_reference", defaultMessage: "Every endpoint with its parameters, a request and an answer." }) },
  ];
  return (
    <>
      <LegacyHashRedirect targets={legacyTargets} />
      <DocsSection id="basics" title={intl.formatMessage({ id: "docs_api.overview_basics", defaultMessage: "The API at a glance" })}>
        <dl className="ad-facts-list" data-testid="docs-api-overview-facts">
          <div>
            <dt>{intl.formatMessage({ id: "docs_api.base_url", defaultMessage: "Base URL" })}</dt>
            <dd>
              <code>{API_BASE_URL}</code>
            </dd>
          </div>
          <div>
            <dt>{intl.formatMessage({ id: "docs_api.format", defaultMessage: "Format" })}</dt>
            <dd>{intl.formatMessage({ id: "docs_api.format_json", defaultMessage: "JSON in and out; a refusal is problem+json with a stable code." })}</dd>
          </div>
          <div>
            <dt>{intl.formatMessage({ id: "docs_api.keys", defaultMessage: "Keys" })}</dt>
            <dd>
              {intl.formatMessage(
                { id: "docs_api.keys_where", defaultMessage: "Create one in {link} and send it as a Bearer token." },
                {
                  link: (
                    <Link key="keys" href={KEYS_PAGE}>
                      {intl.formatMessage({ id: "docs_api.quickstart_key_link", defaultMessage: "Settings → API keys" })}
                    </Link>
                  ),
                }
              )}
            </dd>
          </div>
          <div>
            <dt>{intl.formatMessage({ id: "docs_api.contract", defaultMessage: "Contract" })}</dt>
            <dd>
              <a href={OPENAPI_PATH} data-testid="docs-api-openapi">
                <code>{OPENAPI_PATH}</code>
              </a>
            </dd>
          </div>
          <div>
            <dt>{intl.formatMessage({ id: "docs_api.mcp", defaultMessage: "MCP" })}</dt>
            <dd>
              {intl.formatMessage(
                { id: "docs_api.mcp_parity", defaultMessage: "The same operations and limits as {link} for AI apps." },
                {
                  link: (
                    <Link key="mcp" href={MCP_GUIDE_HREF}>
                      {intl.formatMessage({ id: "docs_api.mcp_link", defaultMessage: "Postory's MCP server" })}
                    </Link>
                  ),
                }
              )}
            </dd>
          </div>
        </dl>
      </DocsSection>
      <DocsSection id="next" title={intl.formatMessage({ id: "docs_api.overview_next", defaultMessage: "Where to go next" })}>
        <ul className="ad-cards" data-testid="docs-api-overview-cards">
          {cards.map(({ page, line }) => (
            <li key={page}>
              <Link href={pageHref(page)}>
                <span className="t">
                  {labels.page(page)}
                  <span className="go" aria-hidden="true">
                    →
                  </span>
                </span>
                <span className="l">{line}</span>
              </Link>
            </li>
          ))}
        </ul>
      </DocsSection>
    </>
  );
}
