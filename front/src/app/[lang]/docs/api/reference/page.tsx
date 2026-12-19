import { JsonLd } from "@/components/seo/JsonLd";

import { apiOperations, byTag } from "../apiDocs";
import { ReferenceIndex } from "../ApiReference";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/reference";

export const metadata = docsMetadata({
  path: PATH,
  title: `API reference – ${DOCS_TITLE}`,
  description:
    "Every Postory API endpoint by group: accounts, drafts, posts, deliveries, media, archive, insights, imports and webhooks.",
});

export default function ReferenceRoute() {
  const operations = apiOperations();
  const groups = byTag(operations).map(([tag, ops]) => ({
    tag,
    ops: ops.map(({ id, method, path }) => ({ id, method, path })),
  }));
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "API reference", path: PATH }])} />
      <DocsArticle page="reference" toc>
        <ReferenceIndex groups={groups} count={operations.length} />
      </DocsArticle>
    </>
  );
}
