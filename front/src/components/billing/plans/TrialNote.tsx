/** No trial here: nothing is refused for one. */
export function useTrialRefuses(_kind: "image" | "video"): (price: number | null) => boolean {
  return () => false;
}

export function useTrialImageCap(_enabled = true): number | null {
  return null;
}

export function TrialNote(_props: { kind: "image" | "video"; price?: number | null; className?: string }) {
  return null;
}
