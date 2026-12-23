"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { DateField, TimeField } from "@/components/ui/date-time-field";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Hint } from "@/components/ui/tooltip";
import { apiRequest } from "@/services/api";
import { cn } from "@/lib/utils";

import { TikTokMedia } from "./TikTokMedia";
import {
  BRANDED_AUDIENCES, BRANDED_POLICY_URL, CAPTION_MAX, MUSIC_URL, TITLE_MAX, issueOf, localParts, minutesSeconds,
  nextHour, scheduledAt, type Issue, type Preview,
} from "./tiktokReview";

export interface Done { mode: string; at: Date | null }

interface TikTokReviewFormProps {
  data: Preview;
  path: string;
  /** The `at` the calendar link carried: the delivery time it starts with. */
  at: string | null;
  /** Where "Back to editing" goes: the draft in the calendar. */
  editHref: string | null;
  onDone: (done: Done) => void;
  /** A refusal of the confirm, or null as a new attempt starts. */
  onIssue: (issue: Issue | null) => void;
}

function Counter({ value, max }: { value: string; max: number }) {
  return <span className="text-xs tabular-nums text-muted-foreground">{value.length}/{max}</span>;
}

function CheckRow({ id, label, sub, note, checked, disabled, onChange, hint }: {
  id: string; label: string; sub?: string; note?: string; checked: boolean; disabled?: boolean;
  onChange: (value: boolean) => void; hint?: string;
}) {
  return (
    <div className="flex items-start gap-3">
      <Hint content={disabled ? hint : undefined}>
        <Checkbox id={id} checked={checked} disabled={disabled} className="mt-px"
          onCheckedChange={(value) => onChange(value === true)} />
      </Hint>
      <div className="grid min-w-0 gap-1">
        <Label htmlFor={id} className={cn("leading-5", disabled && "text-muted-foreground")}>{label}</Label>
        {sub && <p className="text-xs text-muted-foreground">{sub}</p>}
        {note && <p className="text-xs text-muted-foreground">{note}</p>}
      </div>
    </div>
  );
}

function Field({ id, label, aside, children }: { id: string; label: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <Label htmlFor={id}>{label}</Label>
        {aside}
      </div>
      {children}
    </div>
  );
}

/** The creator's own choices for one TikTok post, as TikTok's Content Sharing Guidelines ask for them. */
export function TikTokReviewForm({ data, path, at, editHref, onDone, onIssue }: TikTokReviewFormProps) {
  const intl = useIntl();
  const t = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage });
  const scopes = data.scopes;
  const canDirect = scopes.includes("video.publish");
  const canInbox = scopes.includes("video.upload");
  const [files, setFiles] = useState(data.media);
  const [photoTitle, setPhotoTitle] = useState("");
  const [caption, setCaption] = useState(data.caption);
  const [mode, setMode] = useState(canDirect ? "DIRECT_POST" : "MEDIA_UPLOAD");
  const [when, setWhen] = useState(() => localParts(at));
  const [today] = useState(() => localParts(new Date().toISOString()).date);
  const [visibility, setVisibility] = useState("");
  const [comments, setComments] = useState(false);
  const [duet, setDuet] = useState(false);
  const [stitch, setStitch] = useState(false);
  const [commercial, setCommercial] = useState(false);
  const [brand, setBrand] = useState(false);
  const [partner, setPartner] = useState(false);
  const [ai, setAi] = useState(data.defaults?.is_aigc ?? false);
  const [cover, setCover] = useState(0);
  const [busy, setBusy] = useState(false);
  const [past, setPast] = useState(false);
  const [key] = useState(() => crypto.randomUUID());

  const video = files[0]?.type === "video";
  const direct = mode === "DIRECT_POST";
  const creator = data.creator;
  const kind = video ? "video" : "photo";
  const limit = creator?.max_video_post_duration_sec ?? 0;
  const length = files[0]?.duration ?? 0;
  const tooLong = video && direct && !!creator && (!length || length > limit);
  const branded = direct && commercial && partner;
  const privateChosen = !!visibility && !BRANDED_AUDIENCES.includes(visibility);
  const at_ = scheduledAt(when.date, when.time);
  const halfTime = !at_ && (!!when.date || !!when.time);
  const permitted = direct ? canDirect : canInbox;

  const privacyLabels: Record<string, string> = {
    PUBLIC_TO_EVERYONE: t("tiktok.review.privacy_everyone", "Everyone"),
    MUTUAL_FOLLOW_FRIENDS: t("tiktok.review.privacy_friends", "Friends"),
    FOLLOWER_OF_CREATOR: t("tiktok.review.privacy_followers", "Followers"),
    SELF_ONLY: t("tiktok.review.privacy_only_me", "Only me"),
  };
  const privateHint = t("tiktok.review.branded_private", "Branded content visibility cannot be set to private.");
  const indicateHint = t("tiktok.review.disclose_required",
    "You need to indicate if your content promotes yourself, a third party, or both.");
  const span = (total: number) => {
    const { minutes, seconds } = minutesSeconds(total);
    return minutes && seconds
      ? intl.formatMessage({ id: "tiktok.review.span_min_sec", defaultMessage: "{minutes} min {seconds} s" }, { minutes, seconds })
      : minutes ? intl.formatMessage({ id: "tiktok.review.span_min", defaultMessage: "{minutes} min" }, { minutes })
      : intl.formatMessage({ id: "tiktok.review.span_sec", defaultMessage: "{seconds} s" }, { seconds });
  };
  const durationText = !length
    ? intl.formatMessage(
      { id: "tiktok.review.duration_unknown", defaultMessage: "Couldn't read this video's length. This account can post videos up to {limit}." },
      { limit: span(limit) })
    : intl.formatMessage(
      { id: "tiktok.review.duration_over", defaultMessage: "This video is {length}. This account can post videos up to {limit}." },
      { length: span(length), limit: span(limit) });

  const reason = !permitted ? t("tiktok.review.permission", "Reconnect TikTok to let Postory post to this account.")
    : tooLong ? durationText
    : direct && !visibility ? (video ? t("tiktok.review.privacy_required_video", "Select who can view this video.")
      : t("tiktok.review.privacy_required_photo", "Select who can view this photo."))
    : direct && commercial && !brand && !partner ? indicateHint
    : branded && privateChosen ? privateHint
    : halfTime ? t("tiktok.review.time_incomplete", "Choose both a date and a time, or clear them to post now.")
    : null;

  function move(index: number, by: -1 | 1) {
    const next = [...files];
    [next[index], next[index + by]] = [next[index + by], next[index]];
    const coverId = files[cover]?.id;
    setCover(Math.max(0, next.findIndex((file) => file.id === coverId)));
    setFiles(next);
  }

  function setDate(date: string) {
    setPast(false);
    setWhen((value) => ({ date, time: date && !value.time ? nextHour() : value.time }));
  }
  function setTime(time: string) {
    setPast(false);
    setWhen((value) => ({ time, date: time && !value.date ? today : value.date }));
  }

  async function send() {
    if (reason || busy) return;
    if (at_ && at_.getTime() <= Date.now()) {
      setPast(true);
      return;
    }
    setBusy(true);
    onIssue(null);
    try {
      await apiRequest(path + "/confirm", { method: "POST", body: {
        version: data.version, previous_delivery: data.previous_delivery, caption, photo_title: video ? "" : photoTitle,
        media_ids: files.map((file) => file.id), scheduled_at: at_ ? at_.toISOString() : null,
        // Pressing the post button under the declaration is the creator's consent.
        music_consent: true, idempotency_key: key, options: {
          post_type: kind, post_mode: mode, privacy_level: direct ? visibility : null,
          allow_comment: direct && comments, allow_duet: direct && video && duet, allow_stitch: direct && video && stitch,
          brand_organic_toggle: direct && commercial && brand, brand_content_toggle: branded,
          is_aigc: (direct || !video) && ai, photo_cover_index: video ? 0 : cover,
          video_cover_timestamp_ms: video ? Math.round(cover * 1000) : 0,
        },
      } });
      onDone({ mode, at: at_ });
    } catch (error) {
      onIssue(issueOf(error, "failed"));
    } finally {
      setBusy(false);
    }
  }

  const label = !direct ? t("tiktok.review.send", "Send to TikTok")
    : at_ ? t("tiktok.review.schedule", "Schedule") : t("tiktok.review.post", "Post to TikTok");
  const declaration = { a: (chunks: ReactNode[]) => <a href={MUSIC_URL} target="_blank" rel="noopener noreferrer"
    className="font-medium text-foreground underline underline-offset-2">{chunks}</a> };
  const turnedOff = t("tiktok.review.turned_off", "Turned off in your TikTok settings.");
  const interaction = (id: string, name: string, value: boolean, setter: (v: boolean) => void, off: boolean) =>
    <CheckRow id={id} label={name} checked={value && !off} disabled={off} note={off ? turnedOff : undefined}
      onChange={setter} />;

  return (
    <form className="space-y-6" onSubmit={(event) => { event.preventDefault(); void send(); }}>
      <Card className="gap-5">
        <CardContent className="space-y-5">
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">{t("tiktok.review.posting_to", "Posting to")}</p>
            <div className="flex min-w-0 items-center gap-3">
              <PlatformAvatar platform="tiktok" size={40} avatarUrl={creator?.creator_avatar_url}
                username={creator?.creator_username || data.account} displayName={creator?.creator_nickname} />
              <div className="min-w-0">
                {creator?.creator_nickname && <p className="truncate font-medium">{creator.creator_nickname}</p>}
                <p className="ltr-run truncate text-sm text-muted-foreground">@{creator?.creator_username || data.account}</p>
              </div>
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="tiktok-mode" label={t("tiktok.review.delivery", "How to post")}>
              <Select value={mode} onValueChange={setMode} disabled={!(canDirect && canInbox)}>
                <SelectTrigger id="tiktok-mode"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {canDirect && <SelectItem value="DIRECT_POST">{t("tiktok.review.direct", "Post directly")}</SelectItem>}
                  {canInbox && <SelectItem value="MEDIA_UPLOAD">
                    {t("tiktok.review.inbox", "Send to TikTok inbox to finish editing")}</SelectItem>}
                </SelectContent>
              </Select>
            </Field>
            <Field id="tiktok-date" label={t("tiktok.review.time", "Schedule (optional)")}
              aside={(when.date || when.time) && <Button type="button" variant="link" size="xs" className="h-auto px-0"
                onClick={() => { setPast(false); setWhen({ date: "", time: "" }); }}>
                {t("tiktok.review.now", "Post now")}</Button>}>
              <div className="flex items-center gap-2">
                <DateField id="tiktok-date" value={when.date} min={today} onValueChange={setDate} className="flex-1"
                  aria-label={t("tiktok.review.date", "Date")} />
                <TimeField value={when.time} onValueChange={setTime} className="w-28"
                  aria-label={t("tiktok.review.clock", "Time")} />
              </div>
              <p className={cn("text-xs", past ? "text-block-text" : "text-muted-foreground")}>
                {past ? t("tiktok.review.future", "Choose a future time.")
                  : t("tiktok.review.time_empty", "Leave empty to post now.")}
              </p>
            </Field>
          </div>
        </CardContent>
      </Card>

      <Card className="gap-5">
        <CardHeader><CardTitle>{t("tiktok.review.preview", "Preview")}</CardTitle></CardHeader>
        <CardContent className="space-y-5">
          <TikTokMedia files={files} cover={cover} frameChooser={video && direct} onMove={move} onCover={setCover} />
          {tooLong && <p role="alert" className="text-sm text-block-text">{durationText}</p>}
          {!video && <Field id="tiktok-title" label={t("tiktok.review.photo_title", "Title")}
            aside={<Counter value={photoTitle} max={TITLE_MAX} />}>
            <Input id="tiktok-title" maxLength={TITLE_MAX} value={photoTitle} onChange={(e) => setPhotoTitle(e.target.value)} />
          </Field>}
          {direct || !video
            ? <Field id="tiktok-caption" label={video ? t("tiktok.review.caption", "Caption")
              : t("tiktok.review.description", "Description")} aside={<Counter value={caption} max={CAPTION_MAX} />}>
              <Textarea id="tiktok-caption" value={caption} maxLength={CAPTION_MAX} onChange={(e) => setCaption(e.target.value)} />
            </Field>
            : <p className="text-sm text-muted-foreground">
              {t("tiktok.review.inbox_caption", "Add your video caption in TikTok after opening the inbox notification.")}</p>}
        </CardContent>
      </Card>

      {(direct || !video) && <Card className="gap-5">
        <CardHeader><CardTitle>{t("tiktok.review.settings", "Settings")}</CardTitle></CardHeader>
        <CardContent className="space-y-6">
          {direct && creator && <>
            <Field id="tiktok-privacy" label={video ? t("tiktok.review.privacy_video", "Who can view this video")
              : t("tiktok.review.privacy_photo", "Who can view this photo")}>
              <Select value={visibility} onValueChange={setVisibility} required>
                <SelectTrigger id="tiktok-privacy">
                  <SelectValue placeholder={t("tiktok.review.choose", "Select who can view")} />
                </SelectTrigger>
                <SelectContent>
                  {creator.privacy_level_options.filter((option) => privacyLabels[option]).map((option) =>
                    <SelectItem key={option} value={option} disabled={branded && !BRANDED_AUDIENCES.includes(option)}>
                      {privacyLabels[option]}
                    </SelectItem>)}
                </SelectContent>
              </Select>
              {branded && <p className="text-xs text-muted-foreground">{privateHint}</p>}
            </Field>
            <fieldset className="space-y-3">
              <legend className="mb-3 text-sm font-medium">{t("tiktok.review.allow", "Allow users to")}</legend>
              <div className="grid gap-3 sm:grid-cols-3">
                {interaction("tiktok-comment", t("tiktok.review.comment", "Comment"), comments, setComments,
                  creator.comment_disabled)}
                {video && interaction("tiktok-duet", t("tiktok.review.duet", "Duet"), duet, setDuet, creator.duet_disabled)}
                {video && interaction("tiktok-stitch", t("tiktok.review.stitch", "Stitch"), stitch, setStitch,
                  creator.stitch_disabled)}
              </div>
            </fieldset>
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-4">
                <div className="grid min-w-0 gap-1">
                  <Label htmlFor="tiktok-disclose">{t("tiktok.review.disclose", "Disclose post content")}</Label>
                  <p className="text-xs text-muted-foreground">{video
                    ? t("tiktok.review.disclose_help_video", "Turn on to disclose that this video promotes goods or services in exchange for something of value. Your video could promote yourself, a third party, or both.")
                    : t("tiktok.review.disclose_help_photo", "Turn on to disclose that this photo promotes goods or services in exchange for something of value. Your photo could promote yourself, a third party, or both.")}</p>
                </div>
                <Switch id="tiktok-disclose" checked={commercial} onCheckedChange={setCommercial} />
              </div>
              {commercial && <div className="space-y-4 rounded-xl border border-line2 p-4">
                <CheckRow id="tiktok-brand" label={t("tiktok.review.brand", "Your brand")} checked={brand} onChange={setBrand}
                  sub={video ? t("tiktok.review.brand_help_video", "You are promoting yourself or your own business. This video will be classified as Brand Organic.")
                    : t("tiktok.review.brand_help_photo", "You are promoting yourself or your own business. This photo will be classified as Brand Organic.")} />
                <CheckRow id="tiktok-partner" label={t("tiktok.review.partner", "Branded content")} checked={partner}
                  onChange={setPartner} disabled={privateChosen && !partner} hint={privateHint}
                  note={privateChosen && !partner ? privateHint : undefined}
                  sub={video ? t("tiktok.review.partner_help_video", "You are promoting another brand or a third party. This video will be classified as Branded Content.")
                    : t("tiktok.review.partner_help_photo", "You are promoting another brand or a third party. This photo will be classified as Branded Content.")} />
                <p className={cn("text-sm", !brand && !partner ? "text-block-text" : "font-medium")}>
                  {!brand && !partner ? indicateHint
                    : partner ? (video ? t("tiktok.review.label_paid_video", "Your video will be labeled as 'Paid partnership'")
                      : t("tiktok.review.label_paid_photo", "Your photo will be labeled as 'Paid partnership'"))
                    : video ? t("tiktok.review.label_promo_video", "Your video will be labeled as 'Promotional content'")
                      : t("tiktok.review.label_promo_photo", "Your photo will be labeled as 'Promotional content'")}
                </p>
              </div>}
            </div>
          </>}
          <div className="flex items-start justify-between gap-4">
            <div className="grid min-w-0 gap-1">
              <Label htmlFor="tiktok-ai">{t("tiktok.review.ai", "AI-generated content")}</Label>
              <p className="text-xs text-muted-foreground">{t("tiktok.review.ai_help", "TikTok will label this post as AI-generated.")}</p>
            </div>
            <Switch id="tiktok-ai" checked={ai} onCheckedChange={setAi} />
          </div>
        </CardContent>
      </Card>}

      <div className="space-y-3">
        <p className="text-sm text-foreground">
          {branded
            ? <FormattedMessage id="tiktok.review.declaration_branded"
              defaultMessage="By posting, you agree to TikTok's <b>Branded Content Policy</b> and <a>Music Usage Confirmation</a>."
              values={{ ...declaration, b: (chunks: ReactNode[]) => <a href={BRANDED_POLICY_URL} target="_blank"
                rel="noopener noreferrer" className="font-medium text-foreground underline underline-offset-2">{chunks}</a> }} />
            : <FormattedMessage id="tiktok.review.declaration"
              defaultMessage="By posting, you agree to TikTok's <a>Music Usage Confirmation</a>." values={declaration} />}
        </p>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <Hint content={reason} wrapperClassName="w-full sm:w-auto">
            <Button type="submit" variant="accent" size="lg" disabled={!!reason || busy} className="w-full sm:w-auto">
              {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
              {label}
            </Button>
          </Hint>
          {editHref && <Button asChild variant="ghost" size="lg" className="w-full sm:w-auto">
            <Link href={editHref}>{t("tiktok.review.edit", "Back to editing")}</Link></Button>}
        </div>
        {reason && <p className="text-xs text-muted-foreground">{reason}</p>}
        <p className="text-xs text-muted-foreground">{direct
          ? (video ? t("tiktok.review.processing_video", "After you post, it may take a few minutes for TikTok to process your video and show it on your profile.")
            : t("tiktok.review.processing_photo", "After you post, it may take a few minutes for TikTok to process your photo and show it on your profile."))
          : t("tiktok.review.notify", "TikTok will send this to your TikTok inbox. Open the notification in the TikTok app to finish editing and post.")}</p>
      </div>
    </form>
  );
}
