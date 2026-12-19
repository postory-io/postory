export interface PaywallGate {
  surface: string;
  product: string;
  cost_credits: number | null;
  balance_credits: number | null;
  extra?: Record<string, unknown>;
}

export function usePaywallViewed(_gate: PaywallGate | null, _options: { open?: boolean; openKey?: unknown } = {}): void {}
