import type { ShowcaseItem as SiteItem, ShowcaseMedia } from "@/components/landing/showcase/types";
import type { ConfirmedChatPhoto } from "@/services/chatAttachments";

export type { ShowcaseMedia };
/** An example as the site draws it. */
export type ShowcaseItem = SiteItem;

export interface ShowcaseUseAnswer {
  mode: "video" | "image" | "post";
  prompt: string;
  photos: ConfirmedChatPhoto[];
  settings: { model?: string | null; aspect?: string | null; resolution?: string | null; duration?: number | null; sound?: boolean | null };
}

/** This edition comes with no examples made by its authors: the start page shows its own posts alone. */
export async function getPublicShowcase(_placement?: string): Promise<ShowcaseItem[]> {
  return [];
}

export function openShowcaseExample(_itemId: string): Promise<ShowcaseUseAnswer> {
  return Promise.reject(new Error("This edition has no examples"));
}
