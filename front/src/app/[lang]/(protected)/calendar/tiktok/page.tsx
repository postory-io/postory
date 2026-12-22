"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { PageBody } from "@/components/layout/PageBody";
import { AppTopBar } from "@/components/layout/topbar/AppTopBar";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { useNetworks } from "@/contexts/NetworksContext";
import { calendarPostUrl } from "@/lib/postsListUrl";
import { apiRequest } from "@/services/api";

import { TikTokReviewForm, type Done } from "./TikTokReviewForm";
import { issueOf, nextReviewHref, type Issue, type Preview } from "./tiktokReview";

function TikTokPreview({ params, available }: { params: URLSearchParams; available?: boolean }) {
  const intl = useIntl();
  const t = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage });
  const post = params.get("post");
  const account = params.get("account");
  const path = post && account ? "/api/posts/" + encodeURIComponent(post) + "/tiktok/" + encodeURIComponent(account) : null;
  // The calendar's `?focus=` link: the draft this post came from, in the user's last view.
  const editHref = post ? calendarPostUrl(post) : null;
  // The same post waits for another TikTok account of the user too: each is confirmed on its own.
  const nextHref = nextReviewHref(params);
  const [data, setData] = useState<Preview | null>(null);
  const [error, setError] = useState<Issue | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [load, setLoad] = useState(0);
  useEffect(() => {
    if (!path || !available) return;
    let live = true;
    // Fresh creator info on every open (TikTok's guidelines): a reopen refetches it too.
    apiRequest<Preview>(path + "/preview").then((value) => {
      if (live) setData(value);
    }).catch((e: unknown) => {
      if (live) setError(issueOf(e, "unavailable"));
    });
    return () => { live = false };
  }, [path, available, load]);

  const reopen = () => { setError(null); setData(null); setLoad((n) => n + 1); };
  const permitted = !!data && data.scopes.some((scope) => ["video.publish", "video.upload"].includes(scope));
  const issue: Issue | null = !path ? "incomplete" : available === false ? "restricted"
    : error ?? (data && !permitted ? "permission" : null);
  const messages: Record<Issue, string> = {
    restricted: t("tiktok.review.restricted", "This TikTok preview is unavailable for your account."),
    incomplete: t("tiktok.review.incomplete", "This preview link is incomplete. Open the draft from your calendar."),
    unavailable: t("tiktok.review.unavailable", "Could not open this preview. Open the draft from your calendar."),
    changed: t("tiktok.review.changed", "The draft changed. Reopen the preview to confirm it."),
    permission: t("tiktok.review.permission", "Reconnect TikTok to let Postory post to this account."),
    cannot_post: t("tiktok.review.cannot_post", "TikTok isn't letting this account post right now. Try again later."),
    failed: t("tiktok.review.failed", "Could not confirm this TikTok delivery."),
  };
  const action = issue === "changed"
    ? <Button type="button" variant="outline" size="sm" onClick={reopen}>{t("tiktok.review.reopen", "Reopen preview")}</Button>
    : issue === "permission"
      ? <Button asChild variant="outline" size="sm">
        <Link href="/settings/channels">{t("tiktok.review.reconnect", "Go to Channels")}</Link></Button>
      : issue && issue !== "restricted"
        ? <Button asChild variant="outline" size="sm">
          <Link href="/calendar">{t("tiktok.review.open_calendar", "Open calendar")}</Link></Button>
        : null;

  return (
    <PageBody width="narrow" className="space-y-6 pt-4 md:pt-6">
      {/* Once confirmed there is nothing left to edit here: the top bar goes to the calendar too. */}
      <AppTopBar back={done
        ? { href: "/calendar", label: t("tiktok.review.back", "Back to calendar"), iconBelowSm: true }
        : editHref
        ? { href: editHref, label: t("tiktok.review.edit", "Back to editing"), iconBelowSm: true }
        : { href: "/calendar", label: t("tiktok.review.calendar", "Calendar"), iconBelowSm: true }}
        title={t("tiktok.review.title", "Review TikTok post")} />
      {issue && !done && (
        <Alert>
          <AlertCircle aria-hidden="true" />
          <AlertDescription className="gap-3 text-foreground">
            <p>{messages[issue]}</p>
            {action}
          </AlertDescription>
        </Alert>
      )}
      {done ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3" role="status">
            <CheckCircle2 className="size-6 text-spot-text" aria-hidden="true" />
            <p className="text-base font-medium">
              {done.mode !== "DIRECT_POST" ? t("tiktok.review.done_inbox", "Sent to your TikTok inbox")
                : done.at ? intl.formatMessage({ id: "tiktok.review.done_scheduled", defaultMessage: "Scheduled for {when}" },
                  { when: intl.formatDate(done.at, { dateStyle: "medium", timeStyle: "short" }) })
                  : t("tiktok.review.done_now", "Your post is on its way to TikTok")}
            </p>
            <p className="text-sm text-muted-foreground">
              {done.mode !== "DIRECT_POST"
                ? t("tiktok.review.done_inbox_help", "Open the notification in the TikTok app to finish editing and post.")
                : t("tiktok.review.queued", "Follow its status in the calendar.")}
            </p>
            {nextHref && <p className="text-sm">
              {t("tiktok.review.next_account_help", "This post also waits for your confirmation on another TikTok account.")}
            </p>}
            <div className="flex flex-wrap gap-2">
              {nextHref && <Button asChild variant="accent" size="sm">
                <Link href={nextHref}>{t("tiktok.review.next_account", "Review the next account")}</Link>
              </Button>}
              <Button asChild variant="outline" size="sm">
                <Link href="/calendar">{t("tiktok.review.back", "Back to calendar")}</Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : data && available && permitted && (!error || error === "failed") ? (
        <TikTokReviewForm data={data} path={path!} at={params.get("at")} editHref={editHref} onDone={setDone}
          onIssue={(next) => { setError(next); if (next) window.scrollTo({ top: 0, behavior: "smooth" }); }} />
      ) : !issue && (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          {t("tiktok.review.loading", "Loading preview…")}
        </p>
      )}
    </PageBody>
  );
}

function AccountPreview({ params }: { params: URLSearchParams }) {
  const catalog = useNetworks();
  return <TikTokPreview params={params} available={catalog?.networks.some(network => network.platform === "tiktok")} />;
}

function PreviewFromUrl() {
  const query = useSearchParams().toString();
  const params = new URLSearchParams(query);
  return params.get("account") && params.get("post")
    ? <AccountPreview key={query} params={params} />
    : <TikTokPreview key={query} params={params} />;
}

export default function ReviewPage() {
  return <Suspense><PreviewFromUrl /></Suspense>;
}
