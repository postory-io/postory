"use client";

import { useState, type FormEvent } from "react";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { accountLabel as sharedAccountLabel, channelKindName } from "@/lib/platformNames";
import { useCreditCosts } from "@/hooks/useCreditCosts";
import { chatPriceOf } from "@/lib/chatPrices";
import { slotsOffAmong } from "@/lib/postingSlots";
import { savedTextModel } from "@/lib/savedModels";
import { FeedModeField } from "@/components/feeds/FeedModeField";
import { MAX_DRAFTS_PER_HOUR, refusalText } from "@/components/feeds/feedText";
import { PlanCapNote } from "@/components/billing/plans/PlanCapNote";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { previewFeed, type FeedMode, type FeedPreview } from "@/services/feeds";
import type { ConnectorResponse } from "@/types/connector";

export function accountLabel(account: ConnectorResponse): string {
  return `${sharedAccountLabel(account)} · ${channelKindName(account.platform)}`;
}

/**
 * A new feed: its address, a Preview of its newest three items, the accounts
 * it writes for and what happens to each draft. "Schedule automatically" is
 * never the default. What the feed shows now is recorded as seen when it is
 * added; only items published after that become drafts.
 */
export function FeedCreateCard({
  accounts,
  maxAccounts,
  busy,
  disabled,
  onCreate,
}: {
  accounts: ConnectorResponse[];
  maxAccounts: number;
  busy: boolean;
  /** At the cap: the form says so instead of failing on submit. */
  disabled: boolean;
  onCreate: (input: { url: string; connection_ids: string[]; mode: FeedMode }) => Promise<boolean>;
}) {
  const intl = useIntl();
  // One item's turn: a message on the user's model, the post it writes and the link it reads (`item_parts`,
  // back/app/services/feeds/studio.py).
  const costs = useCreditCosts();
  const text = chatPriceOf(costs, savedTextModel());
  const itemCredits = text && costs?.link !== undefined ? text.message + text.post + costs.link : null;
  const [url, setUrl] = useState("");
  const [preview, setPreview] = useState<FeedPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  // One account is ticked for you; with several the choice is yours.
  const initialChosen = () => (accounts.length === 1 ? [accounts[0].id] : []);
  const [chosen, setChosen] = useState<string[]>(initialChosen);
  const [mode, setMode] = useState<FeedMode>("draft");

  const toggle = (id: string, on: boolean) =>
    setChosen((current) => (on ? [...current, id].slice(0, maxAccounts) : current.filter((c) => c !== id)));

  const runPreview = async () => {
    if (!url.trim()) return;
    setPreviewing(true);
    try {
      setPreview(await previewFeed(url.trim()));
    } catch (error) {
      setPreview(null);
      toast.error(refusalText(intl, error, intl.formatMessage({ id: "feeds.preview_error", defaultMessage: "Could not read that feed." })));
    } finally {
      setPreviewing(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!url.trim() || chosen.length === 0) return;
    if (await onCreate({ url: url.trim(), connection_ids: chosen, mode })) {
      setUrl("");
      setPreview(null);
      setChosen(initialChosen());
      setMode("draft");
    }
  };

  const off = busy || disabled;

  return (
    <Card data-testid="feed-create">
      <CardHeader>
        <CardTitle className="text-base">
          {intl.formatMessage({ id: "feeds.create_title", defaultMessage: "Add a feed" })}
        </CardTitle>
        <CardDescription>
          {intl.formatMessage({
            id: "feeds.create_hint",
            defaultMessage:
              "Follow a blog or news site's RSS feed. Each new article becomes a post draft for your channels, with its link.",
          })}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="feed-url">{intl.formatMessage({ id: "feeds.url", defaultMessage: "Feed address" })}</Label>
            <div className="flex max-w-xl flex-col gap-2 sm:flex-row">
              <Input
                id="feed-url"
                type="url"
                inputMode="url"
                value={url}
                maxLength={2000}
                onChange={(event) => {
                  setUrl(event.target.value);
                  setPreview(null);
                }}
                placeholder="https://example.com/feed.xml"
                data-testid="feed-url"
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="shrink-0 sm:h-auto sm:self-stretch"
                disabled={previewing || !url.trim()}
                onClick={() => void runPreview()}
                data-testid="feed-preview"
              >
                {previewing && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                {intl.formatMessage({ id: "feeds.preview", defaultMessage: "Preview" })}
              </Button>
            </div>
          </div>

          {preview && (
            <div className="flex max-w-xl flex-col gap-2 rounded-xl border p-3" data-testid="feed-preview-result">
              <p className="text-sm font-medium">
                {preview.title ?? preview.url}
                <span className="ml-2 text-xs font-normal text-muted-foreground">
                  {intl.formatMessage(
                    { id: "feeds.preview_count", defaultMessage: "{count, plural, one {# item} other {# items}} now" },
                    { count: preview.entry_count }
                  )}
                </span>
              </p>
              {preview.entries.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {intl.formatMessage({ id: "feeds.preview_empty", defaultMessage: "The feed has no items yet." })}
                </p>
              ) : (
                <ul className="flex flex-col gap-1">
                  {preview.entries.map((entry, index) => (
                    <li key={`${entry.url ?? ""}-${index}`} className="min-w-0 truncate text-xs" data-testid="feed-preview-entry">
                      {entry.url ? (
                        <a href={entry.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2 hover:text-spot-text">
                          {entry.title ?? entry.url}
                        </a>
                      ) : (
                        entry.title
                      )}
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-xs text-muted-foreground">
                {intl.formatMessage({
                  id: "feeds.preview_seed_hint",
                  defaultMessage: "These are already published: they are marked as seen. Drafts start with the next new item.",
                })}
              </p>
            </div>
          )}

          <fieldset className="flex min-w-0 flex-col gap-2 border-t pt-4 pointer-coarse:gap-0">
            <legend className="mb-2 text-sm font-medium">
              {intl.formatMessage(
                { id: "feeds.accounts", defaultMessage: "Write drafts for (up to {max})" },
                { max: maxAccounts }
              )}
            </legend>
            {accounts.length === 0 ? (
              <p className="text-xs text-muted-foreground" data-testid="feed-no-accounts">
                {intl.formatMessage({ id: "feeds.no_accounts", defaultMessage: "Connect a channel first to get drafts for it." })}
              </p>
            ) : (
              accounts.map((account) => (
                <label key={account.id} className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
                  <Checkbox
                    checked={chosen.includes(account.id)}
                    disabled={off || (!chosen.includes(account.id) && chosen.length >= maxAccounts)}
                    onCheckedChange={(on) => toggle(account.id, on === true)}
                    data-testid={`feed-account-${account.id}`}
                  />
                  <span className="min-w-0 truncate">{accountLabel(account)}</span>
                </label>
              ))
            )}
          </fieldset>

          <FeedModeField
            value={mode}
            disabled={off}
            onChange={setMode}
            idPrefix="feed-create"
            slotsOff={slotsOffAmong(chosen, accounts).length > 0}
          />

          {/* What a feed spends and how to stop it, before it is added:
              one Studio turn per item for all its accounts (back/app/services/feeds/studio.py),
              hourly polls (ingest.POLL_INTERVAL), drafts.MAX_DRAFTS_PER_HOUR per feed. */}
          <p className="text-xs text-muted-foreground" data-testid="feed-create-cost">
            {intl.formatMessage(
              {
                id: "feeds.cost_rule",
                defaultMessage:
                  "Postory checks the feed every hour and drafts at most {max} articles an hour per feed.",
              },
              { max: MAX_DRAFTS_PER_HOUR, priced: itemCredits === null ? "no" : "yes", credits: itemCredits ?? 0 },
            )}
          </p>

          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="submit"
              size="sm"
              variant="accent"
              disabled={off || !url.trim() || chosen.length === 0}
              data-testid="feed-create-submit"
            >
              {busy && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
              {intl.formatMessage({ id: "feeds.create", defaultMessage: "Add feed" })}
            </Button>
            {disabled && (
              <PlanCapNote
                metric="feeds"
                testId="feed-cap"
                full={intl.formatMessage({ id: "feeds.error.limit", defaultMessage: "You follow the most feeds allowed. Remove one to add another." })}
              />
            )}
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
