"use client"

import { useEffect, useState } from "react"

import type { ElementFile, Element } from "@/types/elements"

import { elementImagesIn } from "./elementReferences"
import { elementTokens } from "./elementTokens"

/** The longest an image's price and send wait for the elements to be read. */
export const ELEMENT_WAIT_MS = 8000

/** What `useElements` says of its list. */
interface ElementsRead {
  items: Element[]
  isLoading: boolean
  loaded: boolean
  failed: boolean
}

export interface ElementImages {
  images: ElementFile[]
  /** The text holds an `@word` and the kit is not read yet: no price is final, nothing is sent. */
  checking: boolean
  /** It holds an `@word` and the kit could not be read in time: the server counts and refuses. */
  unknown: boolean
  /** Price it with photos: an item has a picture, or one may ("up to N" is never less than the charge). */
  withPhotos: boolean
}

/** The elements pictures an image drawn from `text` takes, and whether that can be told yet. */
export function useElementImages(text: string | null | undefined, kit: ElementsRead): ElementImages {
  const named = elementTokens(text ?? "").length > 0
  const waiting = named && kit.isLoading && !kit.loaded
  const [late, setLate] = useState(false)
  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(() => setLate(true), ELEMENT_WAIT_MS)
    return () => clearTimeout(timer)
  }, [waiting])

  const images = elementImagesIn(text, kit.items)
  const checking = waiting && !late
  const unknown = named && !checking && (kit.failed || waiting)
  return { images, checking, unknown, withPhotos: images.length > 0 || unknown }
}
