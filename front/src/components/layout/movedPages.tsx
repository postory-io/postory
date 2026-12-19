import type { ReactNode } from "react";

/**
 * Pages that left this product for another one: none in this edition. The shell wraps its pages in the provider
 * and asks where a signed-out visitor of a moved page goes (null: to sign in, like everyone else).
 */
export function MovedPagesProvider({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

export function movedPageExit(): string | null {
  return null;
}
