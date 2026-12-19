interface Experiment {
  key: string;
}

/** No experiments here: the middleware gives nobody a visitor id. */
export const VISITOR_COOKIE = "po_vid";
export const FORCE_COOKIE = "po_ab_force";
export const LANDING_HERO: Experiment = { key: "" };
export const BLOG_PROMO: Experiment = { key: "" };

export function isLive(_experiment: Experiment): boolean {
  return false;
}
