"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { ExternalLink, Loader2, RefreshCw } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { SettingsSection } from "@/components/settings/SettingsSection";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { Switch } from "@/components/ui/switch";
import { TimeAgo } from "@/components/ui/time-ago";
import { failedActionText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import {
  changeCloudLink, endCloudLink, makeCloudLink, readCloudLink, syncCloudLink, type CloudLink, type CloudSocialAccount,
} from "@/services/cloudLink";
import { cn } from "@/lib/utils";

const POLL_MS = 10_000;

/** What stops the link, by the code the copy keeps of it; null for a code with no words of its own. */
function faultText(code: string | null | undefined, intl: IntlShape): string | null {
  switch (code) {
    case "cloud_unreachable":
      return intl.formatMessage({ id: "cloud_link.fault.unreachable", defaultMessage: "Postory Cloud can’t be reached. Trying again on its own." });
    case "cloud_key_refused":
      return intl.formatMessage({ id: "cloud_link.fault.key", defaultMessage: "Postory Cloud does not accept this key. Create a new one there and paste it here." });
    case "cloud_not_postory":
      return intl.formatMessage({ id: "cloud_link.fault.address", defaultMessage: "There is no Postory Cloud at this address. Check POSTORY_CLOUD_URL on your server." });
    case "app_paused":
      return intl.formatMessage({ id: "cloud_link.fault.paused", defaultMessage: "Access for this copy is paused on Postory Cloud. Resume it there to go on." });
    case "own_copies_off":
      return intl.formatMessage({ id: "cloud_link.fault.closed", defaultMessage: "Postory Cloud does not take copies right now." });
    case "copy_key_required":
      return intl.formatMessage({ id: "cloud_link.fault.app_key", defaultMessage: "This key is for apps. On Postory Cloud, create a key for your own copy and paste that one." });
    case "cloud_link_from_settings":
      return keyInSettingsText(intl);
    case "subscription_required":
      return intl.formatMessage({ id: "cloud_link.fault.plan", defaultMessage: "Your Postory Cloud account has no active plan, so nothing is published through it." });
    default:
      return null;
  }
}

function keyInSettingsText(intl: IntlShape): string {
  return intl.formatMessage({
    id: "cloud_link.key_in_settings",
    defaultMessage: "This copy’s link to Postory Cloud is set by POSTORY_CLOUD_KEY in your server’s settings. Change it there.",
  });
}

/** How a Postory key starts: a shape, not words, so it has no translation. */
const KEY_SHAPE = "pst_…";

/** Settings → Postory Cloud: link this copy with a key, then what the link does and how it is going. */
export function CloudLinkPanel() {
  const intl = useIntl();
  const [link, setLink] = useState<CloudLink | null>(null);
  const [failed, setFailed] = useState(false);

  const read = useCallback(() => readCloudLink().then(
    (answer) => { setLink(answer); setFailed(false); },
    () => setFailed(true),
  ), []);
  useEffect(() => {
    void read();
    const timer = setInterval(() => { if (document.visibilityState === "visible") void read(); }, POLL_MS);
    return () => clearInterval(timer);
  }, [read]);

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "cloud_link.title", defaultMessage: "Postory Cloud" })}
      description={intl.formatMessage({
        id: "cloud_link.about",
        defaultMessage: "Link this copy to your Postory Cloud account: no social network apps or AI keys of your own needed.",
      })}
      contentClassName="flex flex-col gap-6"
    >
      {link?.linked ? <Linked link={link} onChange={setLink} />
        // The server links its owner by its key: no one links by hand, so the two never cross.
        : link?.key_in_settings ? (
          <p className="rounded-2xl border border-line2 p-4 text-sm text-muted-foreground" data-testid="cloud-link-key-in-settings">
            {keyInSettingsText(intl)}
          </p>
        )
        : link ? <LinkForm link={link} onLinked={setLink} />
        : failed ? (
          <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
            <span>{intl.formatMessage({ id: "cloud_link.load_failed", defaultMessage: "Couldn’t load the link to Postory Cloud." })}</span>
            <Button variant="outline" onClick={() => void read()}>
              {intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}
            </Button>
          </div>
        ) : <Loader2 className="mx-auto size-6 animate-spin text-muted-foreground" />}
    </SettingsSection>
  );
}

function LinkForm({ link, onLinked }: { link: CloudLink; onLinked: (link: CloudLink) => void }) {
  const intl = useIntl();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [fault, setFault] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setFault(null);
    try {
      onLinked(await makeCloudLink(key));
      toast.success(intl.formatMessage({ id: "cloud_link.linked", defaultMessage: "Linked to Postory Cloud" }));
    } catch (error) {
      const code = error instanceof ApiError ? error.code : null;
      setFault(
        // Nothing tries a link again on its own: the person does.
        (code === "cloud_unreachable"
          ? intl.formatMessage({ id: "cloud_link.fault.unreachable_now", defaultMessage: "Postory Cloud can’t be reached right now. Try again in a moment." })
          : faultText(code, intl))
        ?? failedActionText(error, intl, intl.formatMessage({ id: "cloud_link.link_failed", defaultMessage: "Couldn’t link this copy. Try again." })),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card data-testid="cloud-link-form">
      <CardHeader>
        <CardTitle>{intl.formatMessage({ id: "cloud_link.form.title", defaultMessage: "Link your account" })}</CardTitle>
        <CardDescription>
          <ul className="list-disc space-y-1 pl-4">
            <li>{intl.formatMessage({ id: "cloud_link.gives.publish", defaultMessage: "Publish to the channels you connect on Postory Cloud" })}</li>
            <li>{intl.formatMessage({ id: "cloud_link.gives.ai", defaultMessage: "Use its AI for chat, images and videos, paid from that account’s credits" })}</li>
            <li>{intl.formatMessage({ id: "cloud_link.gives.sync", defaultMessage: "Keep posts, media, labels and skills the same in both places" })}</li>
          </ul>
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex flex-col gap-5">
          <div className="flex flex-col items-start gap-2">
            <p className="text-sm font-medium">
              {intl.formatMessage({ id: "cloud_link.form.create", defaultMessage: "1. Create a key for your own copy on Postory Cloud" })}
            </p>
            {/* Said before the click: a new account there starts a plan or the trial before it can make a key. */}
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage({ id: "cloud_link.form.needs_plan", defaultMessage: "Linking needs a Postory Cloud plan or its free trial." })}
            </p>
            <Button asChild variant="outline" size="sm">
              {/* noreferrer hides this server from the cloud; utm_source is how a sign-up from a copy is counted. */}
              <a href={`${link.url}/settings/api-keys?utm_source=self_hosted`} target="_blank" rel="noopener noreferrer">
                <ExternalLink className="mr-1.5 size-3.5" aria-hidden />
                {intl.formatMessage({ id: "cloud_link.open", defaultMessage: "Open Postory Cloud" })}
              </a>
            </Button>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="cloud-key">{intl.formatMessage({ id: "cloud_link.form.paste", defaultMessage: "2. Paste the key here" })}</Label>
            <Input
              id="cloud-key" type="password" autoComplete="off" spellCheck={false} placeholder={KEY_SHAPE} className="max-w-md"
              value={key} onChange={(event) => setKey(event.target.value)} aria-invalid={fault !== null} aria-describedby={fault ? "cloud-key-fault" : undefined}
              data-testid="cloud-key"
            />
            {fault && <p id="cloud-key-fault" role="alert" className="text-sm text-block-text">{fault}</p>}
          </div>
          <Button type="submit" variant="accent" className="self-start" disabled={busy || key.trim().length < 8} data-testid="cloud-link-submit">
            {busy && <Loader2 className="mr-1.5 size-4 animate-spin" aria-hidden />}
            {intl.formatMessage({ id: "cloud_link.form.submit", defaultMessage: "Link this copy" })}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function Linked({ link, onChange }: { link: CloudLink; onChange: (link: CloudLink) => void }) {
  const intl = useIntl();
  const [busy, setBusy] = useState(false);
  const act = async (run: () => Promise<CloudLink>) => {
    setBusy(true);
    try {
      onChange(await run());
    } catch (error) {
      toast.error(failedActionText(error, intl, intl.formatMessage({ id: "cloud_link.change_failed", defaultMessage: "That didn’t work. Try again." })));
    } finally {
      setBusy(false);
    }
  };
  const fault = link.error && (faultText(link.error, intl)
    ?? intl.formatMessage({ id: "cloud_link.fault.other", defaultMessage: "The last exchange did not finish. Trying again on its own." }));
  const account = link.account;
  const inStep = !link.catching_up && link.synced_at;

  return (
    <>
      {/* The key stopped: a new one goes in here, and what waits on Postory Cloud goes on under it. */}
      {link.error === "cloud_key_refused" && !link.from_env && <LinkForm link={link} onLinked={onChange} />}
      <Card data-testid="cloud-link">
        <CardHeader>
          <CardTitle>{intl.formatMessage({ id: "cloud_link.account.title", defaultMessage: "Linked account" })}</CardTitle>
          {account && (
            <CardDescription className="break-words">
              {account.email}
              {" · "}
              {intl.formatMessage({ id: "cloud_link.account.credits", defaultMessage: "{count, plural, one {# credit} other {# credits}}" }, { count: account.credits })}
            </CardDescription>
          )}
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <p className="flex items-start gap-2 text-sm" role="status">
            <span aria-hidden className={cn("mt-1.5 size-2 shrink-0 rounded-full", fault ? "bg-wait" : "bg-run")} />
            <span className={fault ? "text-wait-text" : undefined}>
              {fault || (inStep ? (
                <>
                  {intl.formatMessage({ id: "cloud_link.synced", defaultMessage: "In step. Last checked" })}{" "}
                  <TimeAgo date={inStep} />
                </>
              ) : link.sync_content
                ? intl.formatMessage({ id: "cloud_link.first_sync", defaultMessage: "Linked. Bringing your posts and media over…" })
                : intl.formatMessage({ id: "cloud_link.linked", defaultMessage: "Linked to Postory Cloud" }))}
            </span>
          </p>
          {link.from_env && (
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage({ id: "cloud_link.from_env", defaultMessage: "Linked by POSTORY_CLOUD_KEY on your server. To change or end the link, change it there." })}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => void act(syncCloudLink)} data-testid="cloud-sync">
              <RefreshCw className="mr-1.5 size-3.5" aria-hidden />
              {intl.formatMessage({ id: "cloud_link.sync_now", defaultMessage: "Sync now" })}
            </Button>
            <Button asChild variant="outline" size="sm">
              <a href={link.url} target="_blank" rel="noopener noreferrer">
                <ExternalLink className="mr-1.5 size-3.5" aria-hidden />
                {intl.formatMessage({ id: "cloud_link.open", defaultMessage: "Open Postory Cloud" })}
              </a>
            </Button>
            {!link.from_env && <Unlink disabled={busy} onEnd={() => void act(async () => { await endCloudLink(); return readCloudLink(); })} />}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{intl.formatMessage({ id: "cloud_link.uses.title", defaultMessage: "What the link is used for" })}</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="divide-y divide-line2">
            <Choice
              id="cloud-sync-content" checked={link.sync_content} disabled={busy}
              onChange={(on) => void act(() => changeCloudLink({ sync_content: on }))}
              title={intl.formatMessage({ id: "cloud_link.uses.sync", defaultMessage: "Keep posts and media the same in both places" })}
              about={intl.formatMessage({
                id: "cloud_link.uses.sync_about",
                defaultMessage: "Drafts, scheduled posts, media, folders, labels and skills. Off: only posts for channels connected on Postory Cloud go there.",
              })}
            />
            {link.ai_choice && (
              <Choice
                id="cloud-use-ai" checked={link.use_ai} disabled={busy}
                onChange={(on) => void act(() => changeCloudLink({ use_ai: on }))}
                title={intl.formatMessage({ id: "cloud_link.uses.ai", defaultMessage: "Use AI from Postory Cloud" })}
                about={[
                  intl.formatMessage({
                    id: "cloud_link.uses.ai_about",
                    defaultMessage: "For everyone in this copy, paid from the linked account’s credits. A service your server has its own key for uses that key.",
                  }),
                  link.open_registration && intl.formatMessage({ id: "cloud_link.uses.ai_open_registration", defaultMessage: "Off while anyone can sign up on this server: set REGISTRATION_ENABLED=false to use it." }),
                  account && !account.ai.media && intl.formatMessage({ id: "cloud_link.uses.ai_no_media", defaultMessage: "Images and videos need an active paid plan on Postory Cloud." }),
                ].filter(Boolean).join(" ")}
              />
            )}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{intl.formatMessage({ id: "cloud_link.channels.title", defaultMessage: "Channels from Postory Cloud" })}</CardTitle>
          <CardDescription>
            {intl.formatMessage(
              { id: "cloud_link.channels.about", defaultMessage: "Postory Cloud publishes to them. Connect more in <link>Channels</link>." },
              { link: (chunks) => <Link href="/settings/channels" className="underline underline-offset-4">{chunks}</Link> },
            )}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {link.accounts.length === 0 ? (
            <p className="text-sm text-muted-foreground">{intl.formatMessage({ id: "cloud_link.channels.none", defaultMessage: "No channels are connected there yet." })}</p>
          ) : (
            <ul className="divide-y divide-line2">
              {link.accounts.map((row) => <SocialAccount key={row.id} row={row} />)}
            </ul>
          )}
        </CardContent>
      </Card>

      {link.refused_count > 0 && (
        <Card data-testid="cloud-refused">
          <CardHeader>
            <CardTitle>
              {intl.formatMessage({ id: "cloud_link.refused.title", defaultMessage: "{count, plural, one {# change} other {# changes}} not on Postory Cloud yet" }, { count: link.refused_count })}
            </CardTitle>
            <CardDescription>
              {intl.formatMessage({ id: "cloud_link.refused.about", defaultMessage: "They stay here and are tried again on their own." })}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="divide-y divide-line2">
              {link.refused.map((row) => (
                <li key={`${row.kind}:${row.id}`} className="space-y-0.5 py-3 text-sm first:pt-0 last:pb-0">
                  <p className="truncate font-medium">{row.title ?? intl.formatMessage({ id: "cloud_link.refused.untitled", defaultMessage: "No text" })}</p>
                  <p className="break-words text-muted-foreground">{faultText(row.code, intl) ?? row.message}</p>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
    </>
  );
}

function Choice({ id, checked, disabled, onChange, title, about }: {
  id: string; checked: boolean; disabled: boolean; onChange: (on: boolean) => void; title: string; about: string;
}) {
  return (
    <li className="flex gap-3 py-4 first:pt-0 last:pb-0">
      <div className="min-w-0 flex-1 space-y-1">
        <label htmlFor={id} className="block text-sm font-medium">{title}</label>
        <p id={`${id}-about`} className="text-sm text-muted-foreground">{about}</p>
      </div>
      <Switch id={id} checked={checked} disabled={disabled} onCheckedChange={onChange} aria-describedby={`${id}-about`} />
    </li>
  );
}

function SocialAccount({ row }: { row: CloudSocialAccount }) {
  const intl = useIntl();
  const problem = row.problem === "needs_reconnect"
    ? intl.formatMessage({ id: "cloud_link.channels.reconnect", defaultMessage: "Needs a reconnect on Postory Cloud" })
    : row.problem === "paused"
      ? intl.formatMessage({ id: "cloud_link.channels.paused", defaultMessage: "Paused on Postory Cloud" })
      : row.problem === "connected_here"
        ? intl.formatMessage({ id: "cloud_link.channels.here", defaultMessage: "Connected in this copy too, which publishes to it itself" })
        : null;
  return (
    <li className="flex items-center gap-3 py-3 text-sm first:pt-0 last:pb-0">
      <PlatformBadge platform={row.platform} size={20} />
      <span className="min-w-0 truncate font-medium">{row.username ? `@${row.username}` : row.name}</span>
      {problem && <span className="ml-auto text-right text-wait-text">{problem}</span>}
    </li>
  );
}

function Unlink({ disabled, onEnd }: { disabled: boolean; onEnd: () => void }) {
  const intl = useIntl();
  const label = intl.formatMessage({ id: "cloud_link.end", defaultMessage: "Unlink" });
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="ghost" size="sm" disabled={disabled} data-testid="cloud-unlink">{label}</Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{intl.formatMessage({ id: "cloud_link.end_title", defaultMessage: "Unlink from Postory Cloud?" })}</AlertDialogTitle>
          <AlertDialogDescription>
            {intl.formatMessage({
              id: "cloud_link.end_about",
              defaultMessage: "Posts and media already here stay. The channels connected on Postory Cloud leave this copy, and posts already scheduled there still go out.",
            })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{intl.formatMessage({ id: "settings.local_ai.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
          <AlertDialogAction onClick={onEnd}>{label}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
