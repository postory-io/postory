/** Nothing is bought here: no checkout leaves the page, so nothing has to be kept for it. */
export function keepBeforeCheckout(_save: () => Promise<string | undefined>): () => void {
  return () => {};
}
