import type { ReactNode } from "react";

import { MainLayout } from "@/components/layout/MainLayout";

import { docsNav } from "./docsNav";
import { DocsShell } from "./DocsShell";
import "./docs-api.css";

export { generateStaticParams } from "@/lib/i18n/buildEnglishOnly";

/**
 * Every `/docs/api` page in one docs frame: the
 * public header and footer, a sidebar pinned to the left edge listing the
 * guides and one reference page per contract tag, the page beside it. The
 * sidebar is read from the contract here, on the server.
 */
export default function ApiDocsLayout({ children }: { children: ReactNode }) {
  return (
    <MainLayout>
      <DocsShell nav={docsNav()}>{children}</DocsShell>
    </MainLayout>
  );
}
