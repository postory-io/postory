import { JsonLd } from "@/components/seo/JsonLd";

import { errorsByStatus } from "../apiDocs";
import { ErrorsGuide } from "../ApiDocsLimits";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/errors";

/**
 * `/docs/api/errors` — where a problem+json `type` points
 * (`<this server>/docs/api/errors#<code>`, `api/v1_invoke.PROBLEM_TYPE_BASE`):
 * every code, anchored by its name. Not indexed, as before the docs split.
 */
export const metadata = docsMetadata({
  path: PATH,
  title: `Errors – ${DOCS_TITLE}`,
  description: "Every error code the Postory API answers, with its HTTP status, what it means and what to do.",
  index: false,
});

export default function ApiErrorsRoute() {
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Errors", path: PATH }])} />
      <DocsArticle page="errors" toc>
        <ErrorsGuide errors={errorsByStatus()} />
      </DocsArticle>
    </>
  );
}
