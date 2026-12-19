"use client";

import Link from "@/components/i18n/SiteLink";
import { useIntl } from "react-intl";

import { McpCopySnippet } from "@/components/mcp/McpCopySnippet";

import { CODE_LABELS, WEBHOOK_ENVELOPE, WEBHOOK_VERIFY_NODE, WEBHOOK_VERIFY_PYTHON } from "./apiExamples";
import { tagHref, webhookEventAnchor } from "./docsRoutes";
import { DocsSection } from "./DocsSection";
import type { WebhookEventDoc } from "./webhookEvents";

/** `/docs/api/webhooks`: what Postory sends, how to verify it, each event's shape. The
 *  endpoints that manage webhooks are the reference's Webhooks group. */
export function WebhooksGuide({ events }: { events: WebhookEventDoc[] }) {
  const intl = useIntl();
  return (
    <>
      <p>
        {intl.formatMessage({
          id: "docs_api.webhooks_intro",
          defaultMessage:
            "Postory sends a signed POST to your https:// endpoint when something happens. Add one in Postory → Settings → Webhooks, or with the API (POST /api/v1/webhooks). The signing secret (whsec_…) is shown once. The endpoint must be on a public address: a localhost or private one (a local n8n, say) is refused, so use a tunnel, unless the server's owner allows private addresses with WEBHOOKS_ALLOW_PRIVATE_TARGETS=true.",
        })}
      </p>
      <p>
        {intl.formatMessage(
          { id: "docs_api.webhooks_endpoints", defaultMessage: "Create, test and remove endpoints from code: {link}." },
          {
            link: (
              <Link key="endpoints" href={tagHref("Webhooks")} data-testid="docs-api-webhooks-endpoints">
                {intl.formatMessage({ id: "docs_api.webhooks_endpoints_link", defaultMessage: "the Webhook endpoints reference" })}
              </Link>
            ),
          }
        )}
      </p>

      <DocsSection id="request" title={intl.formatMessage({ id: "docs_api.webhooks_request", defaultMessage: "Request" })}>
        <McpCopySnippet label={intl.formatMessage({ id: "docs_api.webhooks_request", defaultMessage: "Request" })} body={WEBHOOK_ENVELOPE} />
      </DocsSection>

      <DocsSection id="verify" title={intl.formatMessage({ id: "docs_api.webhooks_verify_title", defaultMessage: "Verify a request" })}>
        <p>
          {intl.formatMessage({
            id: "docs_api.webhooks_verify",
            defaultMessage:
              "Verify every request before you trust it (Standard Webhooks): HMAC-SHA256 of “webhook-id.webhook-timestamp.raw body”, keyed by the base64 part of your secret, compared with each v1 signature; refuse a timestamp more than 5 minutes off.",
          })}
        </p>
        <McpCopySnippet label={CODE_LABELS.node} body={WEBHOOK_VERIFY_NODE} testId="docs-api-webhooks-verify" />
        <McpCopySnippet label={CODE_LABELS.python} body={WEBHOOK_VERIFY_PYTHON} />
      </DocsSection>

      <DocsSection id="retries" title={intl.formatMessage({ id: "docs_api.webhooks_retries_title", defaultMessage: "Answer and retries" })}>
        <p>
          {intl.formatMessage({
            id: "docs_api.webhooks_retries",
            defaultMessage:
              "Answer 2xx within 5 seconds. Anything else is retried 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h after the event, with the same webhook-id, so drop an id you have already handled. 410 Gone turns the webhook off. Events about replies and imports need a key with Read your channel data.",
          })}
        </p>
      </DocsSection>

      <DocsSection id="events" title={intl.formatMessage({ id: "docs_api.webhooks_events", defaultMessage: "Events" })}>
        <div className="ad-events" data-testid="docs-api-webhook-events">
          {events.map((event) => (
            <div key={event.name} className="ad-event">
              <h3 id={webhookEventAnchor(event.name)}>
                <code>{event.name}</code>
              </h3>
              <div className="ad-table">
                <table>
                  <tbody>
                    {event.fields.map((field) => (
                      <tr key={field.name}>
                        <td className={field.name.includes(".") ? "n nested" : "n"}>
                          <code>{`data.${field.name}${field.required ? "" : "?"}`}</code>
                        </td>
                        <td className="t">
                          <code>{field.type}</code>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      </DocsSection>
    </>
  );
}
