"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Coins, Loader2, Pencil, RefreshCw, RotateCcw } from "lucide-react";
import { toast } from "sonner";

import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { ApiError } from "@/services/api";
import { getAccountSettings, refreshVoice } from "@/services/connectors";
import type { AccountSettingsResponse, AccountSettingsUpdate } from "@/types/connector";

import { PostingLanguageRow } from "./PostingLanguageRow";
import { hasStructuredVoice, VoiceProfileBody } from "./VoiceProfileBody";
import { useVoiceRefreshWatch } from "./useVoiceRefreshWatch";

/** How often the card re-reads the settings while a data refresh holds the account. */
const DATA_REFRESH_POLL_MS = 5000;

/**
 * The user's edit of the profile: the server's `MAX_VOICE_PROFILE_CHARS`
 * (back/app/schemas/connectors.py) — the built text runs past the instructions cap.
 */
export const MAX_VOICE_PROFILE_CHARS = 4000;

interface VoiceProfileCardProps {
  connectionId: string;
  settings: AccountSettingsResponse;
  setSettings: React.Dispatch<React.SetStateAction<AccountSettingsResponse | null>>;
  onSave: (sectionKey: string, update: AccountSettingsUpdate) => Promise<unknown>;
  readOnly?: boolean;
  /** Offers "Refresh writing profile" (the owner's page); a read-only view leaves it out. */
  canRefresh?: boolean;
}

/**
 * "Writing profile": the "Fit drafts to this channel's past posts" switch, the style
 * profile the writer follows — built, or the user's edit — and the 1-credit
 * "Refresh writing profile". Under `voice_min_posts` posts the switch is off and says why,
 * unless the user wrote the profile: their own text always counts.
 *
 * A network Postory reads no posts from (`voice_buildable` false: LinkedIn)
 * builds nothing: no refresh, no posts count, no "Restore automatic" — the
 * user writes the profile and the switch works once there is one.
 */
export function VoiceProfileCard({
  connectionId,
  settings,
  setSettings,
  onSave,
  readOnly = false,
  canRefresh = false,
}: VoiceProfileCardProps) {
  const intl = useIntl();
  const gate = useOptionalCalendarGate();
  const { openBuyCredits } = useBuyCredits();
  const [editing, setEditing] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const watch = useVoiceRefreshWatch(connectionId, settings, setSettings, (built) => {
    void gate?.refreshUsage?.();
    if (built) {
      toast.success(intl.formatMessage({ id: "connectors.voice.refreshed", defaultMessage: "Writing profile updated" }));
    } else {
      toast.error(
        intl.formatMessage({
          id: "connectors.voice.refresh_failed",
          defaultMessage: "Couldn't update the writing profile.",
        }),
      );
    }
  });

  const buildable = settings.voice_buildable !== false;
  const usingEdit = !settings.voice_profile_auto && !!settings.voice_profile_override?.trim();
  // The server's `voice_profile.voice_ready`, kept live across saves: the user's
  // own profile, or enough posts for the built one.
  const ready = usingEdit || settings.voice_post_count >= settings.voice_min_posts;
  const text = usingEdit ? (settings.voice_profile_override ?? "") : settings.voice_profile_text;
  const busy = starting || watch.running;
  const showRefresh = canRefresh && buildable;
  const dataRefreshing = showRefresh && !!settings.data_refresh_active && !busy;
  const balance = gate?.creditBalance;
  const noCredits = typeof balance === "number" && balance < settings.voice_refresh_price;

  const save = (update: AccountSettingsUpdate) => {
    setSettings((prev) => (prev ? { ...prev, ...update } : prev));
    return onSave("voice_profile", update);
  };

  // A channel data refresh holds the account (the server refuses the style run
  // until it ends): follow it, so the button comes back on its own.
  useEffect(() => {
    if (!dataRefreshing) return;
    const timer = window.setInterval(() => {
      getAccountSettings(connectionId)
        .then((fresh) => {
          if (fresh.data_refresh_active) return;
          setSettings((prev) => (prev ? { ...prev, data_refresh_active: false } : prev));
        })
        .catch((err) => console.error("Failed to follow the data refresh:", err));
    }, DATA_REFRESH_POLL_MS);
    return () => window.clearInterval(timer);
  }, [connectionId, dataRefreshing, setSettings]);

  const startRefresh = async () => {
    setStarting(true);
    try {
      await refreshVoice(connectionId);
      watch.start();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "refresh_active") {
        // A channel data refresh is running: say so and wait for it.
        setSettings((prev) => (prev ? { ...prev, data_refresh_active: true } : prev));
        toast.error(
          intl.formatMessage({
            id: "connectors.voice.refresh_busy",
            defaultMessage: "Channel data is refreshing right now — try again in a minute.",
          }),
        );
      } else if (!(err instanceof ApiError && err.status === 429)) {
        // 429 is no credits: the global limit handler already opened the buy dialog.
        console.error("Failed to start the writing profile refresh:", err);
        toast.error(
          intl.formatMessage({
            id: "connectors.voice.refresh_start_failed",
            defaultMessage: "Couldn't start the writing profile update. Try again in a minute.",
          }),
        );
      }
    } finally {
      setStarting(false);
    }
  };

  return (
    <Card data-testid="voice-profile-card">
      <CardHeader>
        <CardTitle>{intl.formatMessage({ id: "connectors.voice.title", defaultMessage: "Writing profile" })}</CardTitle>
        <div className="mt-3 flex items-center gap-3">
          {/* transparent ::before enlarges the 20px-tall tap target without affecting layout */}
          <Switch
            id="voice-matching"
            className="relative before:absolute before:inset-x-0 before:top-1/2 before:h-11 before:-translate-y-1/2 before:content-['']"
            checked={ready && settings.voice_matching_enabled}
            disabled={readOnly || !ready}
            onCheckedChange={(enabled) => void save({ voice_matching_enabled: enabled })}
          />
          <Label htmlFor="voice-matching" className="text-sm cursor-pointer">
            {buildable
              ? intl.formatMessage({ id: "connectors.voice.matching", defaultMessage: "Fit drafts to this channel's past posts" })
              : intl.formatMessage({ id: "connectors.voice.matching_written", defaultMessage: "Fit drafts to this writing profile" })}
          </Label>
        </div>
        {!ready && buildable && (
          <p className="mt-2 text-sm text-muted-foreground" data-testid="voice-needs-posts">
            {intl.formatMessage(
              {
                id: "connectors.voice.needs_posts",
                defaultMessage: "Needs at least {min, number} posts to build a writing profile — {count, number} so far.",
              },
              { min: settings.voice_min_posts, count: settings.voice_post_count },
            )}
          </p>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        <PostingLanguageRow
          connectionId={connectionId}
          settings={settings}
          setSettings={setSettings}
          save={(update) => onSave("voice_profile", update)}
          readOnly={readOnly}
        />
        {editing !== null ? (
          <Textarea
            value={editing}
            onChange={(e) => setEditing(e.target.value)}
            maxLength={MAX_VOICE_PROFILE_CHARS}
            rows={12}
            placeholder={intl.formatMessage({
              id: "connectors.voice.placeholder",
              defaultMessage: "e.g. Short, plain sentences. First person. No emoji, one hashtag at most.",
            })}
            aria-label={intl.formatMessage({ id: "connectors.voice.title", defaultMessage: "Writing profile" })}
          />
        ) : !usingEdit && hasStructuredVoice(settings.voice_profile) ? (
          <VoiceProfileBody profile={settings.voice_profile!} />
        ) : text ? (
          <p
            className="whitespace-pre-wrap rounded-md border border-input px-4 py-3 text-sm leading-relaxed"
            data-testid="voice-profile-text"
          >
            {text}
          </p>
        ) : (
          <p className="text-sm text-muted-foreground">
            {intl.formatMessage({ id: "connectors.voice.empty", defaultMessage: "No writing profile yet." })}
          </p>
        )}
        {usingEdit && editing === null && buildable && (
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage({ id: "connectors.voice.edited_note", defaultMessage: "Your edit stays when the writing profile updates." })}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {editing !== null ? (
            <>
              <Button
                size="sm"
                // Emptied, a hand-written profile with nothing to restore to is cleared.
                disabled={!editing.trim() && (buildable || !usingEdit)}
                onClick={() => {
                  void save(
                    editing.trim()
                      ? { voice_profile_override: editing, voice_profile_auto: false }
                      : { voice_profile_override: null, voice_profile_auto: true },
                  );
                  setEditing(null);
                }}
              >
                {intl.formatMessage({ id: "connectors.ai_profile.save", defaultMessage: "Save" })}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>
                {intl.formatMessage({ id: "connectors.voice.cancel", defaultMessage: "Cancel" })}
              </Button>
            </>
          ) : (
            <>
              {(text || ready || !buildable) && (
                <Button size="sm" variant="outline" disabled={readOnly} onClick={() => setEditing(text)}>
                  <Pencil className="size-4" />
                  {text
                    ? intl.formatMessage({ id: "connectors.voice.edit", defaultMessage: "Edit" })
                    : intl.formatMessage({ id: "connectors.voice.write", defaultMessage: "Write" })}
                </Button>
              )}
              {usingEdit && buildable && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={readOnly}
                  onClick={() => void save({ voice_profile_auto: true, voice_profile_override: null })}
                >
                  <RotateCcw className="size-4" />
                  {intl.formatMessage({ id: "connectors.voice.restore", defaultMessage: "Restore automatic" })}
                </Button>
              )}
            </>
          )}
        </div>
      </CardContent>
      {(settings.voice_refreshed_at || showRefresh) && (
        <CardFooter className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-muted-foreground">
          {settings.voice_refreshed_at && (
            <span data-testid="voice-refreshed-at">
              {intl.formatMessage(
                { id: "connectors.voice.updated_at", defaultMessage: "Updated {date}" },
                {
                  date: intl.formatDate(settings.voice_refreshed_at, {
                    day: "numeric",
                    month: "short",
                    year: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  }),
                },
              )}
            </span>
          )}
          {showRefresh &&
            (noCredits && !busy ? (
              <Button size="sm" variant="outline" disabled={readOnly} onClick={() => openBuyCredits()}>
                <Coins className="size-4" />
                <NextStepLabel />
              </Button>
            ) : (
              <Button
                size="sm"
                variant="outline"
                data-testid="voice-refresh"
                disabled={readOnly || busy || !ready || dataRefreshing}
                onClick={() => void startRefresh()}
              >
                {busy ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
                {busy
                  ? intl.formatMessage({ id: "connectors.voice.refreshing", defaultMessage: "Updating writing profile…" })
                  : intl.formatMessage(
                      {
                        id: "connectors.voice.refresh",
                        defaultMessage: "Refresh writing profile",
                      },
                      { price: settings.voice_refresh_price },
                    )}
              </Button>
            ))}
          {dataRefreshing && (
            <span data-testid="voice-data-refreshing">
              {intl.formatMessage({
                id: "connectors.voice.data_refreshing",
                defaultMessage: "Channel data is refreshing…",
              })}
            </span>
          )}
        </CardFooter>
      )}
    </Card>
  );
}
