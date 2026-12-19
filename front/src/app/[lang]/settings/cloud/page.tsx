import { notFound } from "next/navigation";

import { CloudLinkPanel } from "@/components/cloudLink/CloudLinkPanel";
import { CLOUD_LINK_PAGE } from "@/components/settings/editionTabs";

/** Settings → Postory Cloud: where a copy people run themselves is linked to it. */
export default function CloudLinkPage() {
  if (!CLOUD_LINK_PAGE) notFound();
  return <CloudLinkPanel />;
}
