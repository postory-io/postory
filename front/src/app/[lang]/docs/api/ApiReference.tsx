"use client";

import Link from "@/components/i18n/SiteLink";
import { Fragment, type ReactNode } from "react";
import { useIntl } from "react-intl";

import { McpCopySnippet } from "@/components/mcp/McpCopySnippet";

import type { ApiBodyField, ApiOperation, ApiParam, FieldFacts } from "./apiDocs";
import { API_BASE_URL } from "./apiExamples";
import { breakAtSlashes } from "./DocsArticle";
import { pageHref, tagHref } from "./docsRoutes";
import { useDocsLabels } from "./useDocsLabels";

const OPENAPI_PATH = "/api/v1/openapi.json";

/** The contract's descriptions mark names with backticks; those render as code. */
function Described({ text }: { text: string }) {
  return (
    <>
      {text.split("\n\n").map((para, p) => (
        <p key={p}>
          {para.split("`").map((piece, index) =>
            index % 2 ? <code key={index}>{piece}</code> : <Fragment key={index}>{piece}</Fragment>
          )}
        </p>
      ))}
    </>
  );
}

function Method({ method }: { method: string }) {
  return (
    <span className="ad-m" data-method={method.toLowerCase()}>
      {method}
    </span>
  );
}

/** What a field's schema says beyond its type, in plain words. */
function useFacts() {
  const intl = useIntl();
  return (facts: FieldFacts): string[] => {
    const out: string[] = [];
    if (facts.default !== undefined) out.push(intl.formatMessage({ id: "docs_api.fact_default", defaultMessage: "Default: {value}" }, { value: facts.default }));
    if (facts.minItems !== undefined && facts.maxItems !== undefined) {
      out.push(intl.formatMessage({ id: "docs_api.fact_items", defaultMessage: "{min}–{max} items" }, { min: facts.minItems, max: facts.maxItems }));
    } else if (facts.maxItems !== undefined) {
      out.push(intl.formatMessage({ id: "docs_api.fact_max_items", defaultMessage: "Up to {max} items" }, { max: facts.maxItems }));
    }
    if (facts.maxLength !== undefined) out.push(intl.formatMessage({ id: "docs_api.fact_max_length", defaultMessage: "Up to {max} characters" }, { max: facts.maxLength }));
    if (facts.minimum !== undefined && facts.maximum !== undefined) {
      out.push(intl.formatMessage({ id: "docs_api.fact_range", defaultMessage: "From {min} to {max}" }, { min: facts.minimum, max: facts.maximum }));
    } else if (facts.maximum !== undefined) {
      out.push(intl.formatMessage({ id: "docs_api.fact_max", defaultMessage: "At most {max}" }, { max: facts.maximum }));
    } else if (facts.minimum !== undefined) {
      out.push(intl.formatMessage({ id: "docs_api.fact_min", defaultMessage: "At least {min}" }, { min: facts.minimum }));
    }
    return out;
  };
}

function FieldName({ name, required, nested }: { name: string; required: boolean; nested?: boolean }) {
  const intl = useIntl();
  return (
    <td className={nested ? "n nested" : "n"}>
      <code>{name}</code>
      {required ? <span className="ad-req">{intl.formatMessage({ id: "docs_api.required", defaultMessage: "required" })}</span> : null}
    </td>
  );
}

function FieldNotes({ description, facts }: { description: string; facts: FieldFacts }) {
  const notes = useFacts()(facts);
  return (
    <td className="d">
      {description ? <Described text={description} /> : null}
      {notes.length ? <span className="ad-facts">{notes.join(" · ")}</span> : null}
    </td>
  );
}

function ParamsTable({ params }: { params: ApiParam[] }) {
  const intl = useIntl();
  return (
    <div className="ad-table fields">
      <table>
        <thead>
          <tr>
            <th>{intl.formatMessage({ id: "docs_api.name", defaultMessage: "Name" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.in", defaultMessage: "In" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.type", defaultMessage: "Type" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.description", defaultMessage: "Description" })}</th>
          </tr>
        </thead>
        <tbody>
          {params.map((param) => (
            <tr key={`${param.where}-${param.name}`}>
              <FieldName name={param.name} required={param.required} />
              <td>{param.where}</td>
              <td className="t">
                <code>{param.type}</code>
              </td>
              <FieldNotes description={param.description} facts={param.facts} />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function BodyTable({ fields }: { fields: ApiBodyField[] }) {
  const intl = useIntl();
  return (
    <div className="ad-table fields">
      <table>
        <thead>
          <tr>
            <th>{intl.formatMessage({ id: "docs_api.field", defaultMessage: "Field" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.type", defaultMessage: "Type" })}</th>
            <th>{intl.formatMessage({ id: "docs_api.description", defaultMessage: "Description" })}</th>
          </tr>
        </thead>
        <tbody>
          {fields.map((field) => (
            <tr key={field.name}>
              <FieldName name={field.name} required={field.required} nested={field.depth > 0} />
              <td className="t">
                <code>{field.type}</code>
              </td>
              <FieldNotes description={field.description} facts={field.facts} />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="ad-block">
      <h3 className="ad-block-h">{title}</h3>
      {children}
    </div>
  );
}

/** One operation: its route, what it does, its parameters and body, a request and an answer. */
function OperationBlock({ op }: { op: ApiOperation }) {
  const intl = useIntl();
  return (
    <section id={op.id} aria-labelledby={`${op.id}-title`} className="ad-op" data-testid="docs-api-operation">
      <h2 id={`${op.id}-title`} className="ad-op-h">
        <Method method={op.method} />{" "}
        <code className="p">{breakAtSlashes(op.path)}</code>
      </h2>
      <div className="ad-op-d">
        <Described text={op.description} />
      </div>
      <ul className="ad-chips">
        <li>
          <span className="k">{intl.formatMessage({ id: "docs_api.scope", defaultMessage: "Scope" })}</span>
          <code>{op.scope || "—"}</code>
        </li>
        <li>
          <span className="k">{intl.formatMessage({ id: "docs_api.limit_class", defaultMessage: "Limit class" })}</span>
          <code>{op.rateClass || "—"}</code>
        </li>
        <li>
          <span className="k">{intl.formatMessage({ id: "docs_api.success", defaultMessage: "Success" })}</span>
          <code>{op.success}</code>
        </li>
      </ul>
      {op.params.length > 0 ? (
        <Block title={intl.formatMessage({ id: "docs_api.parameters", defaultMessage: "Parameters" })}>
          <ParamsTable params={op.params} />
        </Block>
      ) : null}
      {op.body.length > 0 ? (
        <Block title={intl.formatMessage({ id: "docs_api.request_body", defaultMessage: "Request body" })}>
          <BodyTable fields={op.body} />
        </Block>
      ) : null}
      <Block title={intl.formatMessage({ id: "docs_api.example", defaultMessage: "Example" })}>
        <McpCopySnippet
          label={intl.formatMessage({ id: "docs_api.request", defaultMessage: "Request" })}
          body={op.requestExample}
          testId="docs-api-request-example"
        />
        {op.responseExample ? (
          <McpCopySnippet
            label={intl.formatMessage({ id: "docs_api.response", defaultMessage: "Response {status}" }, { status: op.success })}
            body={op.responseExample}
            testId="docs-api-response-example"
          />
        ) : null}
      </Block>
      {op.statuses.length > 0 ? (
        <Block title={intl.formatMessage({ id: "docs_api.other_responses", defaultMessage: "Other responses" })}>
          <dl className="ad-statuses">
            {op.statuses.map((status) => (
              <div key={status.status}>
                <dt>
                  <code>{status.status}</code>
                </dt>
                <dd>
                  <Described text={status.description} />
                </dd>
              </div>
            ))}
          </dl>
        </Block>
      ) : null}
    </section>
  );
}

/** `/docs/api/reference/<tag>`: every operation of one contract tag. The Webhooks group links its events guide. */
export function ReferenceTag({ tag, operations }: { tag: string; operations: ApiOperation[] }) {
  const intl = useIntl();
  return (
    <>
      {tag === "Webhooks" ? (
        <p>
          {intl.formatMessage(
            { id: "docs_api.webhooks_guide_link", defaultMessage: "What each event carries and how to verify a request: {link}." },
            {
              link: (
                <Link key="guide" href={pageHref("webhooks")} data-testid="docs-api-webhooks-guide">
                  {intl.formatMessage({ id: "docs_api.webhooks_guide", defaultMessage: "the webhooks guide" })}
                </Link>
              ),
            }
          )}
        </p>
      ) : null}
      {operations.map((op) => (
        <OperationBlock key={op.id} op={op} />
      ))}
    </>
  );
}

export type ReferenceGroup = { tag: string; ops: Pick<ApiOperation, "id" | "method" | "path">[] };

/** `/docs/api/reference`: every endpoint by group, each linked to its section. */
export function ReferenceIndex({ groups, count }: { groups: ReferenceGroup[]; count: number }) {
  const intl = useIntl();
  const labels = useDocsLabels();
  return (
    <>
      <p>
        {intl.formatMessage(
          {
            id: "docs_api.reference_intro",
            defaultMessage: "{count} operations under {base}. The machine-readable contract is {link}.",
          },
          {
            count,
            base: <code key="base">{API_BASE_URL}</code>,
            link: (
              <a key="openapi" href={OPENAPI_PATH} data-testid="docs-api-openapi">
                <code>{OPENAPI_PATH}</code>
              </a>
            ),
          }
        )}
      </p>
      {groups.map(({ tag, ops }) => (
        <section key={tag} className="ad-group" aria-labelledby={`ref-${tag.toLowerCase()}-title`}>
          <h2 id={`ref-${tag.toLowerCase()}-title`}>
            <Link href={tagHref(tag)}>{labels.tag(tag)}</Link>
          </h2>
          <ul className="ad-endpoints">
            {ops.map((op) => (
              <li key={op.id}>
                <Link href={`${tagHref(tag)}#${op.id}`}>
                  <Method method={op.method} />{" "}
                  <code className="p">{breakAtSlashes(op.path)}</code>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
