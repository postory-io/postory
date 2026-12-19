import { JsonLd } from "@/components/seo/JsonLd";

import { PostModesGuide } from "../ApiDocsGuide";
import { DocsArticle } from "../DocsArticle";
import { docsBreadcrumbs, docsMetadata, DOCS_TITLE } from "../docsMetadata";

const PATH = "/docs/api/post-modes";

export const metadata = docsMetadata({
  path: PATH,
  title: `Post modes – ${DOCS_TITLE}`,
  description:
    "The four modes of POST /api/v1/posts: draft, schedule, queue and publish now, with a request body for each. One call can post to up to 10 social accounts.",
});

export default function PostModesRoute() {
  return (
    <>
      <JsonLd data={docsBreadcrumbs([{ name: "Post modes", path: PATH }])} />
      <DocsArticle page="post-modes">
        <PostModesGuide />
      </DocsArticle>
    </>
  );
}
