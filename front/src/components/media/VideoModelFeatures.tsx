"use client"

import { ArrowRightFromLine, ArrowRightToLine, AudioLines, Film, Image as ImageIcon, Images, UserRound, Volume2, type LucideIcon } from "lucide-react"
import type { CSSProperties } from "react"
import { useIntl, type IntlShape } from "react-intl"

import { Hint } from "@/components/ui/tooltip"
import type { AiVideoModel } from "@/services/aiVideos"

interface Feature {
  key: string
  Icon: LucideIcon
  name: string
  about: string
}

/** What a model can do, from the catalogue's own fields: only what it takes or makes, each with how it works. */
function videoModelFeatures(m: AiVideoModel, { formatMessage }: IntlShape): Feature[] {
  // A reference video or audio turns the photos into references: no frame then.
  const framesNote = m.takes_reference_video || m.takes_reference_audio
    ? [formatMessage({ id: "ai_video.feature_frame_alone", defaultMessage: "Not together with a video or audio reference." })]
    : []
  const features: (Feature | false)[] = [
    (m.frames.length > 0 || !!m.takes_reference_photos) && {
      key: "image", Icon: ImageIcon,
      name: formatMessage({ id: "ai_video.feature_image", defaultMessage: "Your photos" }),
      about: m.people_ok
        ? formatMessage({ id: "ai_video.feature_image_any", defaultMessage: "Add your own picture, any kind." })
        : formatMessage({ id: "ai_video.feature_image_no_people", defaultMessage: "Add your own picture, but not one with a real person." }),
    },
    m.people_ok && {
      key: "people", Icon: UserRound,
      name: formatMessage({ id: "ai_video.feature_people", defaultMessage: "Real people" }),
      about: formatMessage({ id: "ai_video.feature_people_about", defaultMessage: "Photos of real people work too." }),
    },
    m.frames.includes("first_frame") && {
      key: "start", Icon: ArrowRightFromLine,
      name: formatMessage({ id: "ai_video.feature_start", defaultMessage: "Start frame" }),
      about: [formatMessage({ id: "ai_video.feature_start_about", defaultMessage: "Add a photo and the video begins on it." }), ...framesNote].join(" "),
    },
    m.frames.includes("last_frame") && {
      key: "end", Icon: ArrowRightToLine,
      name: formatMessage({ id: "ai_video.feature_end", defaultMessage: "End frame" }),
      about: [formatMessage({ id: "ai_video.feature_end_about", defaultMessage: "Add a second photo and the video ends on it." }), ...framesNote].join(" "),
    },
    !!m.takes_reference_photos && {
      key: "photos", Icon: Images,
      name: formatMessage({ id: "ai_video.feature_photos", defaultMessage: "Photo reference" }),
      about: formatMessage(
        { id: "ai_video.feature_photos_about", defaultMessage: "Shows your character or product in the video, up to {max} photos. {end, select, yes {Add 3 or more, or add them with a video or audio; otherwise 1–2 photos become frames.} other {Add 2 or more: a single photo becomes the start frame.}}" },
        { max: m.max_reference_photos, end: m.frames.includes("last_frame") ? "yes" : "no" },
      ),
    },
    !!m.takes_reference_video && {
      key: "video", Icon: Film,
      name: formatMessage({ id: "ai_video.feature_video", defaultMessage: "Video reference" }),
      about: formatMessage(
        { id: "ai_video.feature_video_about", defaultMessage: "The video follows the motion of yours. Up to {max} clips, {seconds} s in total." },
        { max: m.max_reference_videos, seconds: m.max_reference_seconds },
      ),
    },
    !!m.takes_reference_audio && {
      key: "audio", Icon: AudioLines,
      name: formatMessage({ id: "ai_video.feature_audio", defaultMessage: "Audio reference" }),
      about: formatMessage(
        { id: "ai_video.feature_audio_about", defaultMessage: "The video follows your music or voice. MP3 or WAV, up to {max} files, {seconds} s in total." },
        { max: m.max_reference_audios, seconds: m.max_reference_audio_seconds },
      ),
    },
    {
      key: "sound", Icon: Volume2,
      name: formatMessage({ id: "ai_video.feature_sound", defaultMessage: "Sound" }),
      about: m.sound === "optional"
        ? formatMessage({ id: "ai_video.feature_sound_optional", defaultMessage: "Makes the video with sound. You can turn it off." })
        : formatMessage({ id: "ai_video.feature_sound_always", defaultMessage: "Every video comes with sound." }),
    },
  ]
  return features.filter((f): f is Feature => !!f)
}

/**
 * A model's abilities as a row of icons under its line (icons instead of the "Photo, video & audio
 * reference" labels); hover, focus or a tap says what each one is and how it works. They sit beside the model's
 * radio, never inside it, so a tap on one only explains.
 */
export function VideoModelFeatures({ model, tabbable }: { model: AiVideoModel; tabbable: boolean }) {
  const intl = useIntl()
  const features = videoModelFeatures(model, intl)
  // A phone's row holds five: more make two even lines, never one icon alone on the second.
  const columns = features.length > 5 ? Math.ceil(features.length / 2) : features.length
  return (
    <span className="flex flex-wrap gap-0.5 max-sm:grid max-sm:grid-cols-[repeat(var(--columns),max-content)]" style={{ "--columns": columns } as CSSProperties} data-testid={`ai-video-model-features-${model.id}`}>
      {features.map(({ key, Icon, name, about }) => (
        <Hint
          key={key}
          side="top"
          content={<><span className="block font-semibold">{name}</span>{about}</>}
        >
          <button
            type="button"
            tabIndex={tabbable ? 0 : -1}
            aria-label={name}
            data-feature={key}
            className="inline-flex size-6 cursor-help items-center justify-center rounded-md text-dim outline-none hover:bg-glass-chip hover:text-ink focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring [@media(pointer:coarse)]:size-9"
          >
            <Icon className="size-[15px]" aria-hidden />
          </button>
        </Hint>
      ))}
    </span>
  )
}
