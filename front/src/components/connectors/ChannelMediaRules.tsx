"use client"

import { useId, useState, type ReactNode } from "react"
import { AudioLines, ChevronDown, Image as ImageIcon, ImagePlay, Layers, LayoutGrid, Video, type LucideIcon } from "lucide-react"
import { FormattedMessage, useIntl } from "react-intl"
import { useNetworks } from "@/contexts/NetworksContext"
import { postTypeLabel, ratioLabel } from "@/components/post/postTypeIssues"
import { settingFields } from "@/components/post/networkSettingsSchema"
import { durationLabel, mediaSizeLabel } from "@/lib/mediaLimitLabels"
import { audioFormatNames } from "@/lib/mediaTypes"
import { networkDescriptor, settingsSchema, type NetworkDescriptor } from "@/lib/networkLimits"
import { cn } from "@/lib/utils"

type PostType = NetworkDescriptor["post_types"][number]

/** A number or size the eye looks for in a row of muted labels. */
const strong = (chunks: ReactNode[]) => (
  <span className="whitespace-nowrap font-medium tabular-nums text-foreground">{chunks}</span>
)

/** One limit row: a small icon, a label and its facts joined by dots; wraps at phone width. */
function Row({ icon: Icon, label, facts }: { icon: LucideIcon; label?: ReactNode; facts: ReactNode[] }) {
  return (
    <li className="flex items-start gap-2">
      <Icon aria-hidden className="mt-px size-3.5 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 leading-relaxed">
        {label && <span className="font-medium text-foreground">{label}</span>}
        {facts.map((fact, index) => (
          <span key={index}>
            {(label || index > 0) && <span aria-hidden className="px-1 text-faint">·</span>}
            {fact}
          </span>
        ))}
      </span>
    </li>
  )
}

/** "2–20 photos or videos", "1 video", "up to 10 photos or 1 video": what one post type takes. */
function TypeCount({ type, media }: { type: PostType; media: NetworkDescriptor["media"] }) {
  const min = Math.max(type.min_items, type.media_required ? 1 : 0)
  const kind = type.media_kinds.length === 1 ? type.media_kinds[0] : "any"
  // Photos or a video, never both (Facebook's post): each kind's own count.
  if (kind === "any" && !media.mix_images_and_video && type.max_items > 1) return (
    <FormattedMessage id="connectors.rules.type_photos_or_video"
      defaultMessage="up to <b>{images}</b> {images, plural, one {photo} other {photos}} or <b>{videos}</b> {videos, plural, one {video} other {videos}}"
      values={{ images: Math.min(type.max_items, media.max_images), videos: Math.min(type.max_items, media.max_videos), b: strong }} />
  )
  if (min === type.max_items) return (
    <FormattedMessage id="connectors.rules.type_exact"
      defaultMessage="<b>{count}</b> {count, plural, one {{kind, select, image {photo} video {video} other {photo or video}}} other {{kind, select, image {photos} video {videos} other {photos or videos}}}}"
      values={{ count: min, kind, b: strong }} />
  )
  if (min === 0) return (
    <FormattedMessage id="connectors.rules.type_up_to"
      defaultMessage="up to <b>{max}</b> {max, plural, one {{kind, select, image {photo} video {video} other {photo or video}}} other {{kind, select, image {photos} video {videos} other {photos or videos}}}}"
      values={{ max: type.max_items, kind, b: strong }} />
  )
  return (
    <FormattedMessage id="connectors.rules.type_range"
      defaultMessage="<b>{min}–{max}</b> {max, plural, one {{kind, select, image {photo} video {video} other {photo or video}}} other {{kind, select, image {photos} video {videos} other {photos or videos}}}}"
      values={{ min, max: type.max_items, kind, b: strong }} />
  )
}

/**
 * What a channel's network takes, read from the catalog (`GET /api/networks`,
 * the providers' numbers the composer and the server check): photos, video, GIFs,
 * whether they mix, and each post type's own limits where the network has several.
 * Collapsed under a "Media limits" toggle on every channel card.
 */
export function ChannelMediaRules({ platform }: { platform: string }) {
  const intl = useIntl()
  useNetworks()
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const descriptor = networkDescriptor(platform)
  if (!descriptor) return null
  const { media, post_types: types } = descriptor
  // A cover the account sets in its settings (YouTube's `cover` widget): the post
  // itself takes its video alone, and the photo row is the cover's.
  const coverSetting = settingFields(platform, settingsSchema(platform)).some((field) => field.widget === "cover")
  const size = (bytes: number) => mediaSizeLabel(intl, bytes)
  const formats = media.image_mimes?.map((mime) => (mime === "image/webp" ? "WebP" : mime.split("/")[1].toUpperCase()))

  const perPost = (count: number) => (
    <FormattedMessage id="connectors.rules.per_post" defaultMessage="<b>{count}</b> per post" values={{ count, b: strong }} />
  )
  const sizeEach = (bytes: number) => (
    <FormattedMessage id="connectors.rules.size_each" defaultMessage="up to <b>{size}</b> each" values={{ size: size(bytes), b: strong }} />
  )
  const sizeUpTo = (bytes: number) => (
    <FormattedMessage id="connectors.rules.size_up_to" defaultMessage="up to <b>{size}</b>" values={{ size: size(bytes), b: strong }} />
  )
  const duration = (seconds: number) => (
    <FormattedMessage id="connectors.rules.duration" defaultMessage="up to <b>{duration}</b> long"
      values={{ duration: durationLabel(intl, seconds), b: strong }} />
  )

  const photoFacts = coverSetting
    ? [<FormattedMessage key="where" id="connectors.rules.cover_in_settings" defaultMessage="set in {network} settings" values={{ network: descriptor.label }} />]
    : [perPost(media.max_images)]
  if (media.max_image_bytes) photoFacts.push(sizeEach(media.max_image_bytes))
  if (formats?.length) photoFacts.push(<span>{formats.join(", ")}</span>)
  const videoFacts = [perPost(media.max_videos)]
  if (media.max_video_bytes) videoFacts.push(sizeEach(media.max_video_bytes))
  if (media.max_video_seconds) videoFacts.push(duration(media.max_video_seconds))
  const gifFacts = [perPost(media.max_gifs)]
  if (media.max_gif_bytes) gifFacts.push(sizeEach(media.max_gif_bytes))
  // An audio file goes alone, in the formats the network takes (Telegram: MP3, M4A); none: "No audio".
  const audioFacts = [
    <FormattedMessage key="count" id="connectors.rules.audio_alone"
      defaultMessage="<b>{count}</b> {count, plural, one {file} other {files}}, alone" values={{ count: media.max_audios, b: strong }} />,
  ]
  if (media.max_audio_bytes) audioFacts.push(sizeEach(media.max_audio_bytes))
  // Opus rides in an OGG file: named once.
  const audioFormats = audioFormatNames(media.audio_mimes)
  audioFacts.push(<span>{audioFormats.filter((name) => name !== "Opus" || !audioFormats.includes("OGG")).join(", ")}</span>)
  const mixFacts = [media.mix_images_and_video
    ? <FormattedMessage id="connectors.rules.mix_yes" defaultMessage="Photos and videos can go in one post" />
    : <FormattedMessage id="connectors.rules.mix_no" defaultMessage="Photos or a video, not both" />]
  // GIFs are a kind of their own (`networks/validation.py`): X takes one alone, Discord several together.
  if (media.max_gifs === 1) mixFacts.push(<FormattedMessage id="connectors.rules.gif_alone" defaultMessage="a GIF goes alone" />)
  if (media.max_gifs > 1) mixFacts.push(
    <FormattedMessage id="connectors.rules.gifs_apart" defaultMessage="GIFs can't go with photos or videos" />,
  )

  const typeFacts = (type: PostType) => {
    const facts: ReactNode[] = [<TypeCount key="count" type={type} media={media} />]
    if (type.max_video_bytes) facts.push(sizeUpTo(type.max_video_bytes))
    if (type.max_video_seconds) facts.push(duration(type.max_video_seconds))
    if (type.image_aspect?.length === 2) facts.push(
      <FormattedMessage id="connectors.rules.aspect" defaultMessage="ratio <b>{range}</b>"
        values={{ range: type.image_aspect.map(ratioLabel).join("–"), b: strong }} />,
    )
    if (!type.caption) facts.push(<FormattedMessage id="connectors.rules.no_caption" defaultMessage="no caption" />)
    return facts
  }

  return (
    <div className="mt-2 min-w-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        className="tap-target -mx-1.5 inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-muted-foreground outline-none transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <FormattedMessage id="connectors.rules.title" defaultMessage="Media limits" />
        <ChevronDown aria-hidden className={cn(
          "size-3.5 shrink-0 transition-transform duration-200 motion-reduce:transition-none", open && "rotate-180",
        )} />
      </button>
      <div id={panelId} hidden={!open} className="mt-1.5 rounded-lg border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
        <p className="mb-2.5 leading-relaxed">
          <FormattedMessage id="connectors.rules.source" defaultMessage="Limits set by {network}, not by Postory."
            values={{ network: descriptor.label }} />
        </p>
        <ul className="space-y-1.5">
          {media.max_images > 0 && (
            <Row icon={ImageIcon} facts={photoFacts} label={coverSetting
              ? <FormattedMessage id="connectors.rules.cover" defaultMessage="Cover" />
              : <FormattedMessage id="connectors.rules.photos" defaultMessage="Photos" />} />
          )}
          {media.max_videos > 0 && (
            <Row icon={Video} label={<FormattedMessage id="connectors.rules.videos" defaultMessage="Video" />} facts={videoFacts} />
          )}
          {media.max_gifs > 0 && (
            <Row icon={ImagePlay} label={<FormattedMessage id="connectors.rules.gif" defaultMessage="GIF" />} facts={gifFacts} />
          )}
          {media.max_audios > 0
            ? <Row icon={AudioLines} label={<FormattedMessage id="connectors.rules.audio" defaultMessage="Audio" />} facts={audioFacts} />
            : <Row icon={AudioLines} facts={[<FormattedMessage key="none" id="connectors.rules.no_audio" defaultMessage="No audio" />]} />}
          {!coverSetting && <Row icon={Layers} facts={mixFacts} />}
        </ul>
        {types.length > 1 && (
          <div className="mt-3 border-t border-border/60 pt-2.5">
            <p className="mb-1.5 flex items-center gap-2 font-medium text-foreground">
              <LayoutGrid aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
              <FormattedMessage id="connectors.rules.post_types" defaultMessage="Post types" />
            </p>
            <ul className="space-y-1.5 pl-5.5">
              {types.map((type) => (
                <li key={type.id} className="leading-relaxed">
                  <span className="font-medium text-foreground">{postTypeLabel(intl, platform, type)}</span>
                  {typeFacts(type).map((fact, index) => (
                    <span key={index}><span aria-hidden className="px-1 text-faint">·</span>{fact}</span>
                  ))}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  )
}
