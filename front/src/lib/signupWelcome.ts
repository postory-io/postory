import type { UserResponse } from "@/types/auth";

/** No step stands between signing up and the app. */
export function needsSignupWelcome(_user: UserResponse | null | undefined): boolean {
  return false;
}

export function rememberInterruptedPage(_user: UserResponse, _path: string): void {}
