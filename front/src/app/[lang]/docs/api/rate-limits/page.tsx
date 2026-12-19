import { JsonLd } from "@/components/seo/JsonLd";

import { REFERENCE } from "../apiDocs";
import { RateLimitsGuide } from "../ApiDocsLimits";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/rate-limits";

export const metadata = docsMetadata({
  path: PATH,
  title: `Rate limits – ${DOCS_TITLE}`,
  description:
    "Postory API rate limits for each class of call, the 429 answer with Retry-After, and how far apart posts on one account go.",
});

export default function RateLimitsRoute() {
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Rate limits", path: PATH }])} />
      <DocsArticle page="rate-limits">
        <RateLimitsGuide limits={REFERENCE.rate_limits} />
      </DocsArticle>
    </>
  );
}
