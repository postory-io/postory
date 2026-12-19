export interface MovedIntent {
  destination: string;
  product: string | null;
  nextPath: string | null;
}

/** Nothing has moved out of this edition. */
export function movedIntent(_params: { ref?: string | null; next?: string | null }): MovedIntent | null {
  return null;
}

export function movedLoginIntent(_next: string | null | undefined): MovedIntent | null {
  return null;
}
