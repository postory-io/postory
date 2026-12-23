"use client"

import { createContext, useContext, type ReactNode } from "react"

import type { PostMedia } from "@/types/post"

/**
 * A control the host lays on each image of a network's read card (the chat's post card: "Put on a background"),
 * whichever layout the network gives them. None: a preview with nothing to press.
 */
const PictureToolContext = createContext<((item: PostMedia) => ReactNode) | null>(null)

export const PictureToolProvider = PictureToolContext.Provider
export const usePictureTool = () => useContext(PictureToolContext)
