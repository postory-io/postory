import { JsonLd } from "@/components/seo/JsonLd";

import { apiOperations } from "../apiDocs";
import { AuthenticationGuide } from "../ApiDocsGuide";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/authentication";

export const metadata = docsMetadata({
  path: PATH,
  title: `Authentication – ${DOCS_TITLE}`,
  description:
    "How Postory API keys work: the Bearer header, the scopes a key may hold, and rotating or revoking a key.",
});

export default function AuthenticationRoute() {
  const scopeCounts: Record<string, number> = {};
  for (const op of apiOperations()) scopeCounts[op.scope] = (scopeCounts[op.scope] ?? 0) + 1;
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Authentication", path: PATH }])} />
      <DocsArticle page="authentication">
        <AuthenticationGuide scopeCounts={scopeCounts} />
      </DocsArticle>
    </>
  );
}
