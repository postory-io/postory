import { JsonLd } from "@/components/seo/JsonLd";

import { WebhooksGuide } from "../ApiDocsWebhooks";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";
import { webhookEvents } from "../webhookEvents";

const PATH = "/docs/api/webhooks";

export const metadata = docsMetadata({
  path: PATH,
  title: `Webhooks – ${DOCS_TITLE}`,
  description:
    "Postory webhooks: the signed events sent when a post is published, fails or is scheduled, a reply arrives or an import ends, and how to verify them.",
});

export default function WebhooksRoute() {
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Webhooks", path: PATH }])} />
      <DocsArticle page="webhooks" toc>
        <WebhooksGuide events={webhookEvents()} />
      </DocsArticle>
    </>
  );
}
