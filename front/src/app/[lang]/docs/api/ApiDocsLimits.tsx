"use client";

import Link from "@/components/i18n/SiteLink";
import { useIntl } from "react-intl";

import { McpCopySnippet } from "@/components/mcp/McpCopySnippet";

import { CODE_LABELS, PROBLEM_EXAMPLE } from "./apiExamples";
import { ERROR_HELP } from "./apiErrors";
import { pageHref } from "./docsRoutes";
import { DocsSection } from "./DocsSection";

/** Where a problem+json `type` points: the code's line on the errors page. */
export const ERRORS_PAGE = "/docs/api/errors";

export type ErrorsByStatus = [number, string[]][];

/** The codes by status, each a link to its line below. */
function ApiErrorTable({ errors }: { errors: ErrorsByStatus }) {
  const intl = useIntl();
  return (
    <div className="ad-table">
      <table data-testid="docs-api-errors">
        <thead>
          <tr>
            <th className="w-20">{intl.formatMessage({ id: "docs_api.status", defaultMessage: "Status" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.codes", defaultMessage: "Codes" })}</th>
          </tr>
        </thead>
        <tbody>
          {errors.map(([status, codes]) => (
            <tr key={status}>
              <td className="n">
                <code>{status}</code>
              </td>
              <td>
                <ul className="ad-codes">
                  {codes.map((code) => (
                    <li key={code}>
                      <a href={`${ERRORS_PAGE}#${code}`}>{code}</a>
                    </li>
                  ))}
                </ul>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Every code, anchored by itself (a problem+json `type` links here), with its status and what to do. */
function ApiErrorList({ errors }: { errors: ErrorsByStatus }) {
  const intl = useIntl();
  return (
    <dl className="ad-errlist" data-testid="docs-api-error-list" data-toc-skip="">
      {errors.flatMap(([status, codes]) =>
        codes.map((code) => (
          <div key={code} id={code}>
            <dt>
              <span className="s">{status}</span>
              <code>{code}</code>
            </dt>
            <dd>{code in ERROR_HELP ? intl.formatMessage(ERROR_HELP[code as keyof typeof ERROR_HELP]) : null}</dd>
          </div>
        ))
      )}
    </dl>
  );
}

/** `/docs/api/errors`: the problem+json body, the codes by status, then every code. */
export function ErrorsGuide({ errors }: { errors: ErrorsByStatus }) {
  const intl = useIntl();
  return (
    <>
      <DocsSection id="format" title={intl.formatMessage({ id: "docs_api.errors_format", defaultMessage: "What a refusal looks like" })}>
        <p>
          {intl.formatMessage({
            id: "docs_api.errors_intro",
            defaultMessage: "A refusal is an RFC 9457 problem+json body. Branch on code, never on message; extra fields (hint, issues, reset_at) say how to recover.",
          })}
        </p>
        <McpCopySnippet label={CODE_LABELS.problem} body={PROBLEM_EXAMPLE} />
      </DocsSection>
      <DocsSection id="by-status" title={intl.formatMessage({ id: "docs_api.errors_by_status", defaultMessage: "Codes by status" })}>
        <ApiErrorTable errors={errors} />
      </DocsSection>
      <DocsSection id="codes" title={intl.formatMessage({ id: "docs_api.errors_all", defaultMessage: "Every code" })}>
        <ApiErrorList errors={errors} />
      </DocsSection>
    </>
  );
}

export type RateLimits = Record<string, { per: string; limit: number }[]>;

/** `/docs/api/rate-limits`: the classes and their windows. */
export function RateLimitsGuide({ limits }: { limits: RateLimits }) {
  const intl = useIntl();
  const classes: Record<string, string> = {
    READ: intl.formatMessage({ id: "docs_api.class_read", defaultMessage: "Reads" }),
    SEARCH: intl.formatMessage({ id: "docs_api.class_search", defaultMessage: "Searches" }),
    WRITE: intl.formatMessage({ id: "docs_api.class_write", defaultMessage: "Writes" }),
    MEDIA: intl.formatMessage({ id: "docs_api.class_media", defaultMessage: "Media" }),
    DELETE: intl.formatMessage({ id: "docs_api.class_delete", defaultMessage: "Deletes" }),
    PUBLISH: intl.formatMessage({ id: "docs_api.class_publish_all", defaultMessage: "Publishes, schedules and replies" }),
    IMPORT: intl.formatMessage({ id: "docs_api.class_import", defaultMessage: "Imports" }),
  };
  const per = (window: string, limit: number) =>
    window === "minute"
      ? intl.formatMessage({ id: "docs_api.per_minute", defaultMessage: "{limit} per minute" }, { limit })
      : window === "hour"
        ? intl.formatMessage({ id: "docs_api.per_hour", defaultMessage: "{limit} per hour" }, { limit })
        : intl.formatMessage({ id: "docs_api.per_day", defaultMessage: "{limit} per day" }, { limit });

  return (
    <>
      <DocsSection id="limits" title={intl.formatMessage({ id: "docs_api.rate_title", defaultMessage: "Limits per account" })}>
        <p>
          {intl.formatMessage({
            id: "docs_api.rate_intro",
            defaultMessage: "Limits are per Postory account, shared by every key and AI app. Over a limit the answer is 429 rate_limited with a Retry-After header. Posts on one account also go at least 10 minutes apart, at most 30 in any 24 hours; replies 1 a minute, at most 50 in any 24 hours. A pace refusal answers 409 with next_allowed_at, not 429.",
          })}
        </p>
      </DocsSection>
      <DocsSection id="classes" title={intl.formatMessage({ id: "docs_api.rate_classes_title", defaultMessage: "Limits by class" })}>
        <div className="ad-table">
          <table data-testid="docs-api-rate-limits">
            <thead>
              <tr>
                <th>{intl.formatMessage({ id: "docs_api.class", defaultMessage: "Class" })}</th>
                <th>{intl.formatMessage({ id: "docs_api.limit", defaultMessage: "Limit" })}</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(limits).map(([cls, windows]) => (
                <tr key={cls}>
                  <td>
                    {classes[cls] ?? cls} <code className="ad-dim">{cls}</code>
                  </td>
                  <td>{windows.map((w) => per(w.per, w.limit)).join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          {intl.formatMessage(
            { id: "docs_api.rate_reference", defaultMessage: "Each endpoint in the {link} names its limit class." },
            {
              link: (
                <Link key="reference" href={pageHref("reference")}>
                  {intl.formatMessage({ id: "docs_api.reference", defaultMessage: "API reference" })}
                </Link>
              ),
            }
          )}
        </p>
      </DocsSection>
    </>
  );
}
