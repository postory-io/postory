"use client"

import { useId, type ReactNode } from "react"
import { useIntl } from "react-intl"
import { SELECT_TRIGGER, SettingRow } from "@/components/post/settingsForm"
import { TikTokCoverInput } from "@/components/post/TikTokCoverInput"
import { BRANDED_AUDIENCES, postsDirectly, rereadTikTokCreators, tiktokAccountIssue, useTikTokCreators } from "@/components/post/tiktokAccount"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { apiErrorMessage } from "@/lib/apiErrorText"
import { keyedReads } from "@/lib/keyedReads"
import { NETWORK_SETTING_WORDS } from "@/components/post/networkSettingsMessages"
import { getLibraryAsset } from "@/services/mediaLibrary"
import type { PostMedia } from "@/types/post"

/** Where a library file came from: an AI-made video carries TikTok's label unless its owner turns it off. */
const sources = keyedReads(async (id) => (await getLibraryAsset(id)).source ?? null, Number.POSITIVE_INFINITY)

interface TikTokSettingsProps {
  connectionId: string
  values: Record<string, unknown>
  onChange: (patch: Record<string, unknown>) => void
  /** Part 1's attachments, as they go out. */
  media: PostMedia[]
  /** The post goes out as photos. */
  photo: boolean
  disabled: boolean
}

function Check({ label, note, checked, disabled, onChange }: {
  label: string; note?: string; checked: boolean; disabled: boolean; onChange: (value: boolean) => void
}) {
  const id = useId()
  return (
    <div className="flex min-w-0 items-start gap-2 py-1.5">
      <Checkbox id={id} checked={checked} disabled={disabled} className="mt-0.5 size-4" onCheckedChange={(next) => onChange(next === true)} />
      <div className="min-w-0">
        <label htmlFor={id} className="text-[13px] text-foreground">{label}</label>
        {note && <p className="text-xs leading-snug text-muted-foreground">{note}</p>}
      </div>
    </div>
  )
}

/** A switch with its name beside it, its line under both. */
function Toggle({ label, help, checked, disabled, onChange, children, field }: {
  label: string; help: string; checked: boolean; disabled: boolean; onChange: (value: boolean) => void; children?: ReactNode; field: string
}) {
  const id = useId()
  return (
    <div data-field={field} className="flex flex-col gap-1">
      <div className="flex min-h-9 items-center justify-between gap-3">
        <label htmlFor={id} className="min-w-0 text-[13px] text-muted-foreground">{label}</label>
        <Switch id={id} checked={checked} disabled={disabled} onCheckedChange={onChange} />
      </div>
      <p className="text-xs leading-snug text-muted-foreground">{help}</p>
      {children}
    </div>
  )
}

/**
 * How a post goes out on a TikTok account, by TikTok's Content Sharing
 * Guidelines: the owner picks who can view it from what the
 * account allows, no choice made for them the first time; comments, Duet and
 * Stitch start off, and one press turns all of it on. Later posts open with the
 * last choice (`lastSettings.ts`). The commercial disclosure starts off.
 */
export function TikTokSettings({ connectionId, values, onChange, media, photo, disabled }: TikTokSettingsProps) {
  const intl = useIntl()
  const t = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage })
  const modeId = useId()
  const audienceId = useId()
  const { value: read, error } = useTikTokCreators([connectionId])[connectionId] ?? {}
  const creator = read?.creator
  const assetId = media[0]?.mediaType === "video" ? media[0].assetId : undefined
  const fileSources = sources.useReads(assetId ? [assetId] : [])
  const aiVideo = !!assetId && fileSources[assetId]?.value === "ai"

  const direct = postsDirectly(values)
  const audiences = read?.options ?? []
  const audience = audiences.some((option) => option.value === values.privacy_level) ? String(values.privacy_level) : ""
  const audienceWords = NETWORK_SETTING_WORDS["tiktok.privacy_level"].options ?? {}
  const audienceName = (value: string) => (audienceWords[value] ? intl.formatMessage(audienceWords[value]) : value)
  const partner = values.brand_content_toggle === true
  const own = values.brand_organic_toggle === true
  const privateChosen = !!audience && !BRANDED_AUDIENCES.includes(audience)
  const privateHint = t("tiktok.review.branded_private", "Branded content visibility cannot be set to private.")
  const turnedOff = t("tiktok.review.turned_off", "Turned off in your TikTok settings.")

  const interactions = [
    { field: "allow_comment", label: t("tiktok.review.comment", "Comment"), off: !!creator?.comment_disabled },
    ...(photo ? [] : [
      { field: "allow_duet", label: t("tiktok.review.duet", "Duet"), off: !!creator?.duet_disabled },
      { field: "allow_stitch", label: t("tiktok.review.stitch", "Stitch"), off: !!creator?.stitch_disabled },
    ]),
  ]
  const accountIssue = audience ? tiktokAccountIssue(intl, read, values, media[0]) : null
  const failure = error && !read
    ? apiErrorMessage(error, t("tiktok.review.account_failed", "Couldn't read what this TikTok account allows. Try again later."), intl)
    : null

  const allowAll = () => onChange({
    privacy_level: "PUBLIC_TO_EVERYONE",
    ...Object.fromEntries(interactions.map(({ field, off }) => [field, !off])),
  })

  return (
    <>
      {(creator?.can_upload || !direct) && (
        <SettingRow data-field="post_mode" label={t("tiktok.review.delivery", "How to post")} htmlFor={modeId}>
          <Select value={direct ? "DIRECT_POST" : "MEDIA_UPLOAD"} disabled={disabled} onValueChange={(value) => onChange({ post_mode: value })}>
            <SelectTrigger id={modeId} size="sm" className={SELECT_TRIGGER}><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="DIRECT_POST" className="text-[13px]">{t("tiktok.review.direct", "Post directly")}</SelectItem>
              <SelectItem value="MEDIA_UPLOAD" className="text-[13px]">
                {t("tiktok.review.inbox", "Send to TikTok inbox to finish editing")}
              </SelectItem>
            </SelectContent>
          </Select>
        </SettingRow>
      )}
      {failure && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-destructive">
          <p className="min-w-0">{failure}</p>
          <Button type="button" size="sm" variant="outline" onClick={() => rereadTikTokCreators([connectionId])}>
            {t("common.retry", "Retry")}
          </Button>
        </div>
      )}
      {direct && (
        <>
          {creator?.nickname && (
            <p className="text-[13px] text-muted-foreground">
              {t("tiktok.review.posting_to", "Posting to")} <bdi className="font-medium text-foreground">{creator.nickname}</bdi>
            </p>
          )}
          {!audience && !disabled && audiences.some((option) => option.value === "PUBLIC_TO_EVERYONE") && !partner && (
            <div className="flex flex-col items-start gap-1 rounded-md border border-border bg-card p-2.5">
              <Button type="button" size="sm" variant="outline" data-testid="tiktok-allow-all" onClick={allowAll}>
                {t("tiktok.review.allow_all", "Allow everything")}
              </Button>
              <p className="text-xs leading-snug text-muted-foreground">
                {photo
                  ? t("tiktok.review.allow_all_photo", "Everyone can view and comment. Your next posts start with what you choose here.")
                  : t("tiktok.review.allow_all_video", "Everyone can view, comment, Duet and Stitch. Your next posts start with what you choose here.")}
              </p>
            </div>
          )}
          <SettingRow
            data-field="privacy_level"
            required
            htmlFor={audienceId}
            label={photo ? t("tiktok.review.privacy_photo", "Who can view this photo") : t("tiktok.review.privacy_video", "Who can view this video")}
            hint={partner ? privateHint : null}
          >
            <Select value={audience} disabled={disabled || !read} onValueChange={(value) => onChange({ privacy_level: value })}>
              <SelectTrigger id={audienceId} size="sm" aria-required aria-invalid={(!!read && !audience) || undefined} className={SELECT_TRIGGER}>
                <SelectValue placeholder={read || failure
                  ? t("tiktok.review.choose", "Select who can view")
                  : t("posts.platform_settings.choices_loading", "Loading…")} />
              </SelectTrigger>
              <SelectContent>
                {audiences.map((option) => (
                  <SelectItem key={option.value} value={option.value} className="text-[13px]" disabled={partner && !BRANDED_AUDIENCES.includes(option.value)}>
                    {audienceName(option.value)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SettingRow>
          <fieldset data-field="allow_comment">
            <legend className="text-[13px] leading-tight text-muted-foreground">{t("tiktok.review.allow", "Allow users to")}</legend>
            <div className="flex flex-wrap gap-x-5">
              {interactions.map(({ field, label, off }) => (
                <Check key={field} label={label} note={off ? turnedOff : undefined} checked={values[field] === true && !off}
                  disabled={disabled || off} onChange={(next) => onChange({ [field]: next })} />
              ))}
            </div>
          </fieldset>
        </>
      )}
      {media.length > (photo ? 1 : 0) && (photo || direct) && (
        <SettingRow data-field={photo ? "photo_cover_index" : "video_cover_timestamp_ms"} label={t("tiktok.review.cover", "Cover")}>
          <TikTokCoverInput
            media={media}
            value={Number((photo ? values.photo_cover_index : values.video_cover_timestamp_ms) ?? 0)}
            onChange={(value) => onChange({ [photo ? "photo_cover_index" : "video_cover_timestamp_ms"]: value })}
            disabled={disabled}
          />
        </SettingRow>
      )}
      {accountIssue && <p role="alert" className="text-xs text-destructive">{accountIssue}</p>}
      {(direct || photo) && (
        <Toggle field="is_aigc" label={t("tiktok.review.ai", "AI-generated content")} disabled={disabled}
          help={t("tiktok.review.ai_help", "TikTok will label this post as AI-generated.")}
          checked={typeof values.is_aigc === "boolean" ? values.is_aigc : aiVideo} onChange={(next) => onChange({ is_aigc: next })} />
      )}
      {direct && (
        <Toggle field="brand_organic_toggle" label={t("tiktok.review.disclose", "Disclose post content")} disabled={disabled} checked={own || partner}
          help={photo
            ? t("tiktok.review.disclose_help_photo", "Turn on to disclose that this photo promotes goods or services in exchange for something of value. Your photo could promote yourself, a third party, or both.")
            : t("tiktok.review.disclose_help_video", "Turn on to disclose that this video promotes goods or services in exchange for something of value. Your video could promote yourself, a third party, or both.")}
          onChange={(next) => onChange({ brand_organic_toggle: next, brand_content_toggle: false })}>
          {(own || partner) && (
            <div className="rounded-md border border-border px-2.5 py-1">
              {/* One of the two stays on: the switch above turns the disclosure off. */}
              <Check label={t("tiktok.review.brand", "Your brand")} checked={own} disabled={disabled || (own && !partner)}
                note={photo
                  ? t("tiktok.review.brand_help_photo", "You are promoting yourself or your own business. This photo will be classified as Brand Organic.")
                  : t("tiktok.review.brand_help_video", "You are promoting yourself or your own business. This video will be classified as Brand Organic.")}
                onChange={(next) => onChange({ brand_organic_toggle: next })} />
              <Check label={t("tiktok.review.partner", "Branded content")} checked={partner} disabled={disabled || (partner && !own) || (privateChosen && !partner)}
                note={privateChosen && !partner ? privateHint : photo
                  ? t("tiktok.review.partner_help_photo", "You are promoting another brand or a third party. This photo will be classified as Branded Content.")
                  : t("tiktok.review.partner_help_video", "You are promoting another brand or a third party. This video will be classified as Branded Content.")}
                onChange={(next) => onChange({ brand_content_toggle: next })} />
              <p className="py-1.5 text-xs font-medium text-foreground">
                {partner
                  ? photo ? t("tiktok.review.label_paid_photo", "Your photo will be labeled as 'Paid partnership'")
                    : t("tiktok.review.label_paid_video", "Your video will be labeled as 'Paid partnership'")
                  : photo ? t("tiktok.review.label_promo_photo", "Your photo will be labeled as 'Promotional content'")
                    : t("tiktok.review.label_promo_video", "Your video will be labeled as 'Promotional content'")}
              </p>
            </div>
          )}
        </Toggle>
      )}
      {!direct && !photo && (
        <p className="text-xs leading-snug text-muted-foreground">
          {t("tiktok.review.inbox_caption", "Add your video caption in TikTok after opening the inbox notification.")}
        </p>
      )}
      <p className="text-xs leading-snug text-muted-foreground">
        {!direct
          ? t("tiktok.review.notify", "TikTok will send this to your TikTok inbox. Open the notification in the TikTok app to finish editing and post.")
          : photo
            ? t("tiktok.review.processing_photo", "After you post, it may take a few minutes for TikTok to process your photo and show it on your profile.")
            : t("tiktok.review.processing_video", "After you post, it may take a few minutes for TikTok to process your video and show it on your profile.")}
      </p>
    </>
  )
}
