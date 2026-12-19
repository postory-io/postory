import { JsonLd } from "@/components/seo/JsonLd";

import { operationAt } from "../apiDocs";
import { QuickstartGuide } from "../ApiDocsGuide";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/quickstart";

export const metadata = docsMetadata({
  path: PATH,
  title: `Quickstart – ${DOCS_TITLE}`,
  description:
    "Your first Postory API call: create an API key, list your connected social media accounts and save a draft with curl.",
});

export default function QuickstartRoute() {
  // The first draft is the reference's own POST /api/v1/posts example.
  const draft = operationAt("POST", "/api/v1/posts")?.requestExample ?? "";
  const send = operationAt("POST", "/api/v1/generations")?.requestExample;
  const read = operationAt("GET", "/api/v1/generations/{generation_id}")?.requestExample;
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Quickstart", path: PATH }])} />
      <DocsArticle page="quickstart">
        <QuickstartGuide draftCurl={draft} generate={send && read ? { send, read } : undefined} />
      </DocsArticle>
    </>
  );
}
