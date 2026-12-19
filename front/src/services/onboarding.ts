import { apiRequest } from "./api";
import type { OnboardingStatusResponse } from "@/types/onboarding";
import type { UserResponse, MessageResponse } from "@/types/auth";

export async function getOnboardingStatus(): Promise<OnboardingStatusResponse> {
  return apiRequest<OnboardingStatusResponse>("/api/auth/onboarding-status", {
    method: "GET",
  });
}

export async function skipOnboardingStep(step: string): Promise<UserResponse> {
  return apiRequest<UserResponse>(`/api/auth/onboarding/${step}/skip`, {
    method: "PATCH",
  });
}

export async function unskipOnboardingStep(step: string): Promise<UserResponse> {
  return apiRequest<UserResponse>(`/api/auth/onboarding/${step}/unskip`, {
    method: "PATCH",
  });
}

export async function skipAllOnboarding(): Promise<UserResponse> {
  return apiRequest<UserResponse>("/api/auth/onboarding/skip-all", {
    method: "POST",
  });
}

/** Undo skip-all — the journey reads as never hidden (per-item skips stay). */
export async function showOnboarding(): Promise<UserResponse> {
  return apiRequest<UserResponse>("/api/auth/onboarding/show", {
    method: "POST",
  });
}

export async function setOnboardingFlag(flag: string): Promise<MessageResponse> {
  return apiRequest<MessageResponse>(`/api/auth/onboarding/flag/${flag}`, {
    method: "PATCH",
  });
}
