export interface PublicationPrice {
  base: number
  surcharge: number
  xPostsLeft: number | null
  xOverage: number
}

/** Publishing costs nothing. */
export function publicationCost(
  _price: PublicationPrice,
  _targets: readonly { platform: string | null | undefined; parts: readonly string[]; isReply?: boolean }[],
): number {
  return 0
}
