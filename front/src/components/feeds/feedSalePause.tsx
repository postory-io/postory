/** Why a feed waits on a sale (credits, a plan) and the way to buy it: none here, since nothing is sold. */
export function useSalePausedWhy(_maxFeeds: number): Record<string, string> {
  return {};
}

export function SalePauseLink(_props: { status: string }) {
  return null;
}
