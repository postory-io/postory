"use client";

import Link from "@/components/i18n/SiteLink";
import { useIntl } from "react-intl";

import { McpCopySnippet } from "@/components/mcp/McpCopySnippet";
import { MCP_PERMISSIONS } from "@/components/mcp/permissions";
import { AGENT_POST_CREDITS, MORE_POST_CREDITS } from "@/lib/credits";

import { prettyJson } from "./prettyJson";
import { API_BASE_URL, AUTH_HEADER, IDEMPOTENCY_HEADER, KEY_ENV, MODE_BODIES, NOW_ANSWER, type PostMode } from "./apiExamples";
import { pageHref } from "./docsRoutes";
import { DocsSection } from "./DocsSection";

const CURL_ME = `curl ${API_BASE_URL}/me \\\n  -H "Authorization: Bearer ${KEY_ENV}"`;
const CURL_ACCOUNTS = `curl ${API_BASE_URL}/accounts \\\n  -H "Authorization: Bearer ${KEY_ENV}"`;
const KEYS_PAGE = "/settings/api-keys";

function KeysLink() {
  const intl = useIntl();
  return (
    <Link key="keys" href={KEYS_PAGE}>
      {intl.formatMessage({ id: "docs_api.quickstart_key_link", defaultMessage: "Settings → API keys" })}
    </Link>
  );
}

/** The quickstart's last step, for a flow with no AI of its own (n8n, Make, Zapier): the reference's own examples. */
function GenerateStep({ generateCurl, readCurl }: { generateCurl: string; readCurl: string }) {
  const intl = useIntl();
  const terminal = intl.formatMessage({ id: "docs_api.terminal", defaultMessage: "Terminal" });
  return (
    <DocsSection id="generate" title={intl.formatMessage({ id: "docs_api.qs_step_generate", defaultMessage: "5. Have Postory write it" })}>
      <p>
        {intl.formatMessage(
          { id: "docs_api.quickstart_generate", defaultMessage: "No AI in your n8n, Make or Zapier flow? Postory's AI writes the posts and saves drafts." },
          { first: AGENT_POST_CREDITS, more: MORE_POST_CREDITS }
        )}
      </p>
      <McpCopySnippet label={terminal} body={generateCurl} testId="docs-api-curl-generate" />
      <p>{intl.formatMessage({ id: "docs_api.quickstart_generate_wait", defaultMessage: "In n8n, the Postory node (AI → Generate Post) does this and waits for you. In Make (HTTP) or Zapier (Webhooks) send the same method, headers and body. It answers in about 20 seconds; while status is queued or running, wait and read it:" })}</p>
      <McpCopySnippet label={terminal} body={readCurl} testId="docs-api-curl-generation" />
      <p>{intl.formatMessage({ id: "docs_api.quickstart_generate_key", defaultMessage: "A new idempotency_key per request: a retry with the same key answers the same run. needs_input: nothing was saved and message asks; answer with reply_to." })}</p>
    </DocsSection>
  );
}

/** `/docs/api/quickstart`: a key, the first calls, the first draft (the reference's own POST /posts example), and a
 *  post Postory writes where the API serves it. */
export function QuickstartGuide({ draftCurl, generate }: { draftCurl: string; generate?: { send: string; read: string } }) {
  const intl = useIntl();
  const terminal = intl.formatMessage({ id: "docs_api.terminal", defaultMessage: "Terminal" });
  return (
    <>
      <DocsSection id="key" title={intl.formatMessage({ id: "docs_api.qs_step_key", defaultMessage: "1. Create a key" })}>
        <p>
          {intl.formatMessage(
            { id: "docs_api.quickstart_key", defaultMessage: "Create a key in Postory: {link}. It is shown once; keep it in an environment variable." },
            { link: <KeysLink key="keys" /> }
          )}
        </p>
      </DocsSection>
      <DocsSection id="check" title={intl.formatMessage({ id: "docs_api.qs_step_check", defaultMessage: "2. Check the key" })}>
        <p>{intl.formatMessage({ id: "docs_api.quickstart_me", defaultMessage: "Check it: the answer names your account and what the key may do." })}</p>
        <McpCopySnippet label={terminal} body={CURL_ME} testId="docs-api-curl-me" />
      </DocsSection>
      <DocsSection id="accounts" title={intl.formatMessage({ id: "docs_api.qs_step_accounts", defaultMessage: "3. List your accounts" })}>
        <p>{intl.formatMessage({ id: "docs_api.quickstart_accounts", defaultMessage: "List the accounts you connected; each has a connection_id:" })}</p>
        <McpCopySnippet label={terminal} body={CURL_ACCOUNTS} testId="docs-api-curl-accounts" />
      </DocsSection>
      <DocsSection id="first-draft" title={intl.formatMessage({ id: "docs_api.qs_step_draft", defaultMessage: "4. Save your first draft" })}>
        <McpCopySnippet label={terminal} body={draftCurl} testId="docs-api-curl-draft" />
        <p>{intl.formatMessage({ id: "docs_api.quickstart_connection_ids", defaultMessage: "One connection_id is enough; several make one draft for each account." })}</p>
        <p>
          {intl.formatMessage(
            {
              id: "docs_api.quickstart_next",
              defaultMessage: "Next: read {modes} to schedule, queue or publish it, or the {reference} for every call.",
            },
            {
              modes: (
                <Link key="modes" href={pageHref("post-modes")}>
                  {intl.formatMessage({ id: "docs_api.modes", defaultMessage: "Post modes" })}
                </Link>
              ),
              reference: (
                <Link key="reference" href={pageHref("reference")}>
                  {intl.formatMessage({ id: "docs_api.reference", defaultMessage: "API reference" })}
                </Link>
              ),
            }
          )}
        </p>
      </DocsSection>
      {generate && <GenerateStep generateCurl={generate.send} readCurl={generate.read} />}
    </>
  );
}

/** `/docs/api/authentication`: the header, what a key may do, rotation and revoking. */
export function AuthenticationGuide({ scopeCounts }: { scopeCounts: Record<string, number> }) {
  const intl = useIntl();
  const header = intl.formatMessage({ id: "docs_api.header", defaultMessage: "Header" });
  return (
    <>
      <DocsSection id="header" title={intl.formatMessage({ id: "docs_api.auth_send", defaultMessage: "Send the key" })}>
        <p>{intl.formatMessage({ id: "docs_api.auth_header", defaultMessage: "Every call sends the key as a Bearer token:" })}</p>
        <McpCopySnippet label={header} body={AUTH_HEADER} />
        <p>
          {intl.formatMessage(
            { id: "docs_api.auth_where", defaultMessage: "Create and manage keys in {link}. A key is shown once, when you create it." },
            { link: <KeysLink key="keys" /> }
          )}
        </p>
      </DocsSection>
      <DocsSection id="scopes" title={intl.formatMessage({ id: "docs_api.auth_scopes_title", defaultMessage: "What a key may do" })}>
        <p>{intl.formatMessage({ id: "docs_api.auth_scopes", defaultMessage: "A key can do what its permissions allow: read your data, save drafts, publish and schedule (which also lets a key delete a sent post from its network and disconnect an account), refresh channel data. A call outside them answers 403 with the code scope_required." })}</p>
        <div className="ad-table">
          <table data-testid="docs-api-scopes">
            <thead>
              <tr>
                <th>{intl.formatMessage({ id: "docs_api.scope", defaultMessage: "Scope" })}</th>
                <th>{intl.formatMessage({ id: "docs_api.permission", defaultMessage: "Permission on the key" })}</th>
                <th className="num">{intl.formatMessage({ id: "docs_api.endpoints", defaultMessage: "Endpoints" })}</th>
              </tr>
            </thead>
            <tbody>
              {MCP_PERMISSIONS.map((row) => {
                // The drafts row is always on and carries postory:read with it.
                const scopes = row.locked ? ["postory:read", row.scope] : [row.scope];
                return (
                  <tr key={row.scope}>
                    <td className="n">
                      {scopes.map((scope) => (
                        <code key={scope} className="ad-scope">
                          {scope}
                        </code>
                      ))}
                    </td>
                    <td>{intl.formatMessage({ id: row.labelId, defaultMessage: row.label })}</td>
                    <td className="num">{scopes.reduce((sum, scope) => sum + (scopeCounts[scope] ?? 0), 0)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p>{intl.formatMessage({ id: "docs_api.auth_scopes_reference", defaultMessage: "Each endpoint in the reference names the scope it needs." })}</p>
      </DocsSection>
      <DocsSection id="rotate" title={intl.formatMessage({ id: "docs_api.auth_rotate_title", defaultMessage: "Rotate and revoke" })}>
        <p>{intl.formatMessage({ id: "docs_api.auth_revoke", defaultMessage: "You can change what a key may do in Settings → API keys; the key stays the same. Revoking a key stops it at once and cancels the posts it scheduled. Rotating gives a new key; the old one works for 24 more hours." })}</p>
      </DocsSection>
      <DocsSection id="mcp" title={intl.formatMessage({ id: "docs_api.auth_mcp_title", defaultMessage: "The same key in MCP clients" })}>
        <p>{intl.formatMessage({ id: "docs_api.auth_mcp", defaultMessage: "The same key works at the MCP server URL, for n8n and scripts. Calls share the rate limits of AI apps." })}</p>
      </DocsSection>
    </>
  );
}

/** `/docs/api/idempotency`: the header and what a replay answers. */
export function IdempotencyGuide() {
  const intl = useIntl();
  return (
    <DocsSection id="header" title={intl.formatMessage({ id: "docs_api.idempotency_title", defaultMessage: "Retry a write safely" })}>
      <p>
        {intl.formatMessage(
          { id: "docs_api.idempotency_where", defaultMessage: "Send an Idempotency-Key header with any endpoint that lists it in the {link}: posts, drafts, publishing, schedules, replies, uploads and most calls that create something." },
          { link: <Link key="reference" href={pageHref("reference")}>{intl.formatMessage({ id: "docs_api.reference", defaultMessage: "API reference" })}</Link> }
        )}
      </p>
      <McpCopySnippet label={intl.formatMessage({ id: "docs_api.header", defaultMessage: "Header" })} body={IDEMPOTENCY_HEADER} />
      <ul>
        <li>{intl.formatMessage({ id: "docs_api.idempotency_replay", defaultMessage: "The same key with the same request answers the first answer again for 24 hours, with the header Idempotent-Replayed: true. Nothing runs twice." })}</li>
        <li>{intl.formatMessage({ id: "docs_api.idempotency_conflict", defaultMessage: "The same key with a different request answers 409 idempotency_conflict." })}</li>
        <li>{intl.formatMessage({ id: "docs_api.idempotency_media", defaultMessage: "A replayed POST /media answers the same upload URL, which lasts 1 hour: after an hour, send a new key." })}</li>
        <li>{intl.formatMessage({ id: "docs_api.idempotency_cors", defaultMessage: "A browser can read the Idempotent-Replayed and Allow response headers." })}</li>
        <li>{intl.formatMessage({ id: "docs_api.idempotency_generation", defaultMessage: "POST /generations takes idempotency_key in its body instead: the same key answers the same run." })}</li>
      </ul>
      <p>{intl.formatMessage({ id: "docs_api.idempotency_others", defaultMessage: "Other writes ignore the header." })}</p>
    </DocsSection>
  );
}

const MODES = Object.keys(MODE_BODIES) as PostMode[];
const NOW_ANSWER_JSON = prettyJson(NOW_ANSWER);

/** `/docs/api/post-modes`: what each `mode` of POST /api/v1/posts does, with its body. */
export function PostModesGuide() {
  const intl = useIntl();
  const modeText: Record<PostMode, string> = {
    draft: intl.formatMessage({ id: "docs_api.mode_draft", defaultMessage: "Saves a draft (or a thread). Nothing is published." }),
    schedule: intl.formatMessage({ id: "docs_api.mode_schedule", defaultMessage: "Saves it and schedules it for scheduled_at, 2 minutes to 30 days ahead, one delivery per account. No confirmation." }),
    queue: intl.formatMessage({ id: "docs_api.mode_queue", defaultMessage: "Saves it and puts it in each account's next free posting slot; the answer says when. An account with posting slots off is refused with slots_off." }),
    now: intl.formatMessage({ id: "docs_api.mode_now", defaultMessage: "Saves it and answers the preview and a confirmation token (needs_confirmation). Publish with POST /api/v1/drafts/'{post_id}'/publish and the token, never by sending the request again (the resend answers the same draft and a new token). Send \"confirm\": true the first time to publish in one call." }),
  };
  const body = intl.formatMessage({ id: "docs_api.body", defaultMessage: "Body" });
  return (
    <>
      <p>{intl.formatMessage({ id: "docs_api.modes_intro", defaultMessage: "POST /api/v1/posts makes a post in one call; mode says what happens to it." })}</p>
      {MODES.map((mode) => (
        <section key={mode} id={mode} aria-labelledby={`${mode}-title`} className="ad-sec" data-testid={`docs-api-mode-${mode}`}>
          <h2 id={`${mode}-title`}>
            <code>{mode}</code>
          </h2>
          <p>{modeText[mode]}</p>
          <McpCopySnippet label={body} body={MODE_BODIES[mode]} />
          {mode === "now" && (
            <McpCopySnippet
              label={intl.formatMessage({ id: "docs_api.response", defaultMessage: "Response {status}" }, { status: 201 })}
              body={NOW_ANSWER_JSON}
              testId="docs-api-mode-now-answer"
            />
          )}
        </section>
      ))}
      <p className="ad-note">{intl.formatMessage({ id: "docs_api.modes_rule", defaultMessage: "No approval step: a key with the publish permission can publish." })}</p>
    </>
  );
}
