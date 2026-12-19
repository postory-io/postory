"use client"

import { useState } from "react"
import Image from "next/image"

import { cn } from "@/lib/utils"
import type { Skill } from "@/types/skill"

/** The default skills' covers, by slug (a default's slug is fixed), in `public/images/skills`; a changed picture takes a new file name, so no cache serves the old one. */
const DEFAULT_COVERS = new Map([
  ["fix-format", "fix-format"],
  ["post-from-thoughts", "post-from-thoughts"],
  ["post-from-youtube-link", "post-from-youtube-link-red"],
  ["post-from-link", "post-from-link"],
  ["viral-post", "viral-post"],
  ["create-character", "create-character"],
])

type CoverSkill = Pick<Skill, "slug" | "name" | "isDefault" | "coverUrl">

/** A skill's picture: its own (`coverUrl`), a default's art, else none (the drawn cover). */
function coverSrc(skill: CoverSkill): string | null {
  if (skill.coverUrl) return skill.coverUrl
  const file = skill.isDefault ? DEFAULT_COVERS.get(skill.slug) : undefined
  return file ? `/images/skills/${file}.webp` : null
}

interface SkillCoverProps {
  skill: CoverSkill
  /** The width it shows at, for the image's `sizes`. */
  sizes: string
  className?: string
}

/**
 * A skill's cover, filling its box: its picture, or one drawn from its name in the aurora's
 * colours (the same for that skill always). A picture that fails to load falls back to the
 * drawn one. Decorative: the card names the skill.
 */
export function SkillCover({ skill, sizes, className }: SkillCoverProps) {
  const src = coverSrc(skill)
  const [failed, setFailed] = useState<string | null>(null)
  return (
    <span aria-hidden className={cn("relative block overflow-hidden bg-mass", className)} data-testid="skill-cover">
      {src && failed !== src ? (
        <Image
          src={src}
          alt=""
          fill
          sizes={sizes}
          // A user's own picture comes from storage at its own address.
          unoptimized={!!skill.coverUrl}
          onError={() => setFailed(src)}
          className="object-cover"
          draggable={false}
        />
      ) : (
        <DrawnCover skill={skill} />
      )}
    </span>
  )
}

/** The colour pairs a drawn cover takes: the aurora's, and the accents'. */
const PAIRS = [
  ["--aurora-1", "--aurora-5"],
  ["--aurora-3", "--aurora-5"],
  ["--spot-2", "--aurora-2"],
  ["--aurora-4", "--aurora-3"],
  ["--aurora-2", "--spot-2"],
  ["--spot", "--aurora-1"],
] as const

function hashOf(text: string): number {
  let hash = 7
  for (const char of text) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) >>> 0
  return hash
}

/** Cut-paper waves over a soft ground with the skill's first letter, in the default covers' paper look. */
function DrawnCover({ skill }: { skill: CoverSkill }) {
  const hash = hashOf(skill.slug || skill.name)
  const [ground, paper] = PAIRS[hash % PAIRS.length]
  const turn = (hash >>> 4) % 30
  const flip = (hash >>> 9) % 2 === 1
  const letter = [...skill.name.trim()][0]?.toLocaleUpperCase() ?? ""
  return (
    <span className="absolute inset-0 block" style={{ background: `color-mix(in srgb, var(${ground}) 62%, var(--card))` }}>
      <svg
        viewBox="0 0 160 90"
        preserveAspectRatio="xMidYMid slice"
        className="absolute inset-0 size-full"
        style={flip ? { transform: "scaleX(-1)" } : undefined}
      >
        <g style={{ fill: `color-mix(in srgb, var(${paper}) 70%, var(--card))` }}>
          <path opacity=".55" d={`M0 ${30 + turn / 2} C 40 ${8 + turn}, 74 ${62 - turn}, 160 ${18 + turn} V90 H0 Z`} />
          <path opacity=".8" d={`M0 ${58 + turn / 3} C 46 ${40 + turn}, 98 ${88 - turn}, 160 ${48 + turn / 2} V90 H0 Z`} />
        </g>
        <path
          d={`M-4 ${74 - turn / 2} C 40 ${52 + turn / 2}, 96 ${94 - turn}, 164 ${60 + turn / 3}`}
          fill="none"
          strokeWidth="1.2"
          style={{ stroke: "var(--ink)" }}
          opacity=".35"
        />
      </svg>
      <svg viewBox="0 0 160 90" preserveAspectRatio="xMidYMid meet" className="absolute inset-0 size-full">
        <text
          x="80"
          y="47"
          textAnchor="middle"
          dominantBaseline="central"
          fontSize="44"
          style={{ fill: "var(--ink)", fontFamily: "var(--disp)", fontWeight: "var(--weight-display)" }}
        >
          {letter}
        </text>
      </svg>
    </span>
  )
}
