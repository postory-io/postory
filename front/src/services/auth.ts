/**
 * Authentication service methods for API interactions
 */

import {
  apiFormRequest,
  apiRequest,
  clearAuthToken,
  getAuthToken,
  setAuthToken,
} from "./api";
import { replaceStoredAccountToken } from "./storedAccounts";
import type {
  BrowserHandoffCreateResponse,
  BrowserHandoffExchangeResponse,
  BrowserHandoffPlatform,
  BrowserHandoffSurface,
  ChangePasswordRequest,
  ChangePasswordResponse,
  ForgotPasswordRequest,
  GoogleAuthRequest,
  MessageResponse,
  ResetPasswordRequest,
  SetPasswordRequest,
  TokenResponse,
  UpdateProfileRequest,
  RegistrationStatusResponse,
  UserCreate,
  UserResponse,
} from "@/types/auth";

interface BrowserHandoffCreateApiResponse {
  handoff_token: string;
  expires_in: number;
  destination: string;
}

interface BrowserHandoffExchangeApiResponse {
  access_token: string;
  destination: string;
}

/**
 * Register a new user
 */
export async function register(data: UserCreate): Promise<UserResponse> {
  // The API leaves this browser a cookie that says the account's password was chosen here; the letter's link
  // reads it (`verifyEmail`). `include` only matters where the API is another origin (local development).
  return apiRequest<UserResponse>("/api/auth/register", {
    method: "POST",
    body: data,
    skipAuth: true,
    credentials: "include",
  });
}

/**
 * Login with email and password
 * Returns token and stores it in localStorage
 */
export async function login(
  email: string,
  password: string,
  next?: string | null
): Promise<TokenResponse> {
  // OAuth2 login uses form-urlencoded with "username" field for email.
  // `next` becomes the welcome's exit for an account whose welcome is pending.
  const response = await apiFormRequest<TokenResponse>("/api/auth/login", {
    username: email,
    password,
    ...(next ? { next } : {}),
  });

  // Store token on successful login
  setAuthToken(response.access_token);

  return response;
}

/**
 * Authenticate with Google OAuth
 * Returns token and stores it in localStorage
 */
export async function googleAuth(
  data: GoogleAuthRequest
): Promise<TokenResponse> {
  const response = await apiRequest<TokenResponse>("/api/auth/google", {
    method: "POST",
    body: data,
    skipAuth: true,
  });

  // Store token on successful login
  setAuthToken(response.access_token);

  return response;
}

/**
 * Request a password reset email
 */
export async function forgotPassword(
  data: ForgotPasswordRequest
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/forgot-password", {
    method: "POST",
    body: data,
    skipAuth: true,
  });
}

/**
 * Reset password with token
 */
export async function resetPassword(
  data: ResetPasswordRequest
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/reset-password", {
    method: "POST",
    body: data,
    skipAuth: true,
  });
}

/**
 * Verify email with token. Returns access token for auto-login.
 * Sent with this browser's session, if any: an account that already works
 * unconfirmed is confirmed only by its own session (`sign_in_to_confirm`).
 */
export async function verifyEmail(token: string): Promise<TokenResponse> {
  const response = await apiRequest<TokenResponse>(`/api/auth/verify-email/${token}`, {
    method: "GET",
    credentials: "include",
  });
  setAuthToken(response.access_token);
  return response;
}

/**
 * Mail the signed-in account a link that confirms its address (`email_confirmable` on /me).
 */
export async function confirmEmail(): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/confirm-email", { method: "POST" });
}

/**
 * Resend verification email
 */
export async function resendVerification(
  email: string
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/resend-verification", {
    method: "POST",
    body: { email },
    skipAuth: true,
  });
}

/**
 * Get current authenticated user.
 *
 * Piggybacks the browser's IANA timezone so the backend can align email send
 * windows and background-task clocks for users who never open the calendar
 * (previously the only capture point). Best-effort: the profile read works
 * identically without it.
 */
export async function getMe(): Promise<UserResponse> {
  let tz = "";
  // An automation-driven browser (Playwright QA, any webdriver) runs in
  // its own zone, often UTC; sending it would overwrite the real user's saved
  // zone. Only a real user's browser sends the hint.
  const automated = typeof navigator !== "undefined" && navigator.webdriver === true;
  try {
    if (!automated) tz = Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
  } catch {
    // Intl is universal in practice; a failure just means no tz hint.
  }
  const query = tz ? `?tz=${encodeURIComponent(tz)}` : "";
  return apiRequest<UserResponse>(`/api/auth/me${query}`, {
    method: "GET",
  });
}

/**
 * Check if registration is currently enabled
 */
export async function getRegistrationStatus(): Promise<RegistrationStatusResponse> {
  return apiRequest<RegistrationStatusResponse>("/api/auth/registration-status", {
    method: "GET",
    skipAuth: true,
  });
}

/** The networks the secure browser handoff carries (the backend's `BrowserHandoffCreateRequest.platform`). */
const BROWSER_HANDOFF_PLATFORMS: readonly string[] = [
  "x", "threads", "bluesky", "linkedin", "instagram", "facebook", "youtube", "pinterest", "tiktok",
] satisfies BrowserHandoffPlatform[];

export function isBrowserHandoffPlatform(platform: string): platform is BrowserHandoffPlatform {
  return BROWSER_HANDOFF_PLATFORMS.includes(platform);
}

export async function createBrowserHandoff(
  surface: BrowserHandoffSurface,
  platform: BrowserHandoffPlatform,
): Promise<BrowserHandoffCreateResponse> {
  const response = await apiRequest<BrowserHandoffCreateApiResponse>(
    "/api/auth/browser-handoff",
    { method: "POST", body: { surface, platform } },
  );
  return {
    token: response.handoff_token,
    expiresIn: response.expires_in,
    destination: response.destination,
  };
}

/**
 * The browser's live session (if any) goes along: another user's is answered
 * 409 `account_switch_required` with the link unspent, until the user confirms.
 */
export async function exchangeBrowserHandoff(
  ticket: string,
  confirmSwitch = false,
): Promise<BrowserHandoffExchangeResponse> {
  const response = await apiRequest<BrowserHandoffExchangeApiResponse>(
    "/api/auth/browser-handoff/exchange",
    { method: "POST", body: confirmSwitch ? { ticket, confirm_switch: true } : { ticket } },
  );
  setAuthToken(response.access_token);
  return {
    accessToken: response.access_token,
    destination: response.destination,
  };
}

/**
 * Update user profile
 */
export async function updateProfile(
  data: UpdateProfileRequest
): Promise<UserResponse> {
  return apiRequest<UserResponse>("/api/auth/profile", {
    method: "PUT",
    body: data,
  });
}

/** Save the user's own photo, in place of whatever shows. */
export async function uploadAvatar(photo: Blob): Promise<UserResponse> {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(photo);
  });
  return apiRequest<UserResponse>("/api/profile/avatar", {
    method: "PUT",
    body: { image: dataUrl.slice(dataUrl.indexOf(",") + 1) },
  });
}

/** Take the user's own photo off. */
export async function removeAvatar(): Promise<UserResponse> {
  return apiRequest<UserResponse>("/api/profile/avatar", { method: "DELETE" });
}

/**
 * Change password (requires current password)
 */
export async function changePassword(
  data: ChangePasswordRequest
): Promise<MessageResponse> {
  const previousToken = getAuthToken();

  const res = await apiRequest<ChangePasswordResponse>("/api/auth/change-password", {
    method: "PUT",
    body: data,
  });

  // The server revoked every token this account had, its own included, and
  // handed back a replacement. Store it before returning or the next request
  // 401s and the user is logged out by changing their password.
  if (res.access_token) {
    setAuthToken(res.access_token);
    if (previousToken) replaceStoredAccountToken(previousToken, res.access_token);
  }

  return { message: res.message };
}

/**
 * Revoke every session for the current account, this device included.
 *
 * The caller is responsible for clearing local auth and redirecting — the token
 * used to make this call is dead by the time it returns.
 */
export async function logoutAllDevices(): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/logout-all", {
    method: "POST",
  });
}

/**
 * Set password for social-only users
 */
export async function setPassword(
  data: SetPasswordRequest
): Promise<MessageResponse> {
  return apiRequest<MessageResponse>("/api/auth/set-password", {
    method: "PUT",
    body: data,
  });
}

let accountDeletionRunning = false;

/**
 * True while this tab's own `deleteAccount` is unanswered. The account is gone
 * on the server before the answer arrives, so a poll's 401 in between is that
 * deletion, not a dead session (AuthContext's refused-session check).
 */
export function isAccountDeletionRunning(): boolean {
  return accountDeletionRunning;
}

/**
 * Delete user account permanently
 */
export async function deleteAccount(): Promise<void> {
  accountDeletionRunning = true;
  try {
    return await apiRequest<void>("/api/auth/account", { method: "DELETE" });
  } finally {
    accountDeletionRunning = false;
  }
}

/**
 * Logout - clears stored token
 */
export function logout(): void {
  clearAuthToken();
}
