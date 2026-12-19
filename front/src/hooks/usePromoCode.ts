const NO_CODE = {
  code: null as string | null,
  submittableCode: null as string | null,
  offer: null as { kind: string } | null,
  isChecking: false,
  error: null as string | null,
  apply: (_code: string): void => {},
  clear: (): void => {},
};

export function usePromoCode(): typeof NO_CODE {
  return NO_CODE;
}
