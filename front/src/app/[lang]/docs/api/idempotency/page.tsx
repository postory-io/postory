import { JsonLd } from "@/components/seo/JsonLd";

import { IdempotencyGuide } from "../ApiDocsGuide";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/idempotency";

export const metadata = docsMetadata({
  path: PATH,
  title: `Idempotency – ${DOCS_TITLE}`,
  description:
    "Retry Postory API writes safely with an Idempotency-Key header: the first answer is replayed for 24 hours and nothing runs twice.",
});

export default function IdempotencyRoute() {
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Idempotency", path: PATH }])} />
      <DocsArticle page="idempotency">
        <IdempotencyGuide />
      </DocsArticle>
    </>
  );
}
