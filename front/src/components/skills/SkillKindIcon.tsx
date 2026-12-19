import { Clapperboard, Image as ImageIcon, SquareSlash } from "lucide-react"
import type { IntlShape } from "react-intl"

import { Badge } from "@/components/ui/badge"
import type { SkillKind } from "@/types/skill"

/** A skill's kind as an icon: an image skill a picture, a video one a clapperboard, the rest the `/` command. */
export function SkillKindIcon({ kind, className }: { kind: SkillKind; className?: string }) {
  const Icon = kind === "image" ? ImageIcon : kind === "video" ? Clapperboard : SquareSlash
  return <Icon className={className} aria-hidden />
}

/** A skill's kind in words: General (text and images), Image (images only), Video. */
export function skillKindLabel(kind: SkillKind, intl: IntlShape): string {
  if (kind === "image") return intl.formatMessage({ id: "skills.kind.image", defaultMessage: "Image" })
  if (kind === "video") return intl.formatMessage({ id: "skills.kind.video", defaultMessage: "Video" })
  return intl.formatMessage({ id: "skills.kind.general", defaultMessage: "General" })
}

/** The kind as a quiet pill, icon and word: the Settings card and the composer's skills popup draw the same one. */
export function SkillKindBadge({ kind, intl, size }: { kind: SkillKind; intl: IntlShape; size?: "default" | "sm" }) {
  return (
    <Badge variant="default" size={size} data-testid="skill-kind" data-kind={kind}>
      <SkillKindIcon kind={kind} />
      {skillKindLabel(kind, intl)}
    </Badge>
  )
}
