"use client";

import { useEffect } from "react";
import { useParams, useRouter } from "next/navigation";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { PageBody } from "@/components/layout/PageBody";
import { PageHeader } from "@/components/layout/PageHeader";

/**
 * The old insights URL, kept alive as a client redirect to `/accounts/{id}/data`.
 *
 * A `next.config.ts` redirect would have been tidier and is WRONG here: the
 * source pattern that catches `/accounts/insights/:id` also catches the sibling
 * `/accounts/insights/callback`, which is the Threads OAuth return route — a
 * config redirect would swallow every Threads connect.
 */
export default function ConnectorInsightsRedirectPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const intl = useIntl();

  useEffect(() => {
    // `replace`, not `push`: this URL should not sit in the back stack between
    // the accounts page and the Data page.
    router.replace(`/accounts/${params.id}/data`);
  }, [params.id, router]);

  return (
    <PageBody width="narrow">
      <PageHeader title={intl.formatMessage({ id: "nav.channels", defaultMessage: "Channels" })} />
      <div className="flex items-center justify-center py-24">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    </PageBody>
  );
}
