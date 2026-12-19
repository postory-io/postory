import type { ReactNode } from "react";

export function useCreditReturnPath(): string | undefined {
  return undefined;
}

export function CreditReturnScope({ children }: { path: string; children: ReactNode }) {
  return <>{children}</>;
}
