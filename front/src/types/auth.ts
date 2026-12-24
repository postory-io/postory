import type { AiModels } from "./creator-settings";
/**
 * TypeScript types for authentication matching backend Pydantic schemas
 */
import type { Locale } from "@/lib/i18n/config";
import type { LocalAiTransport } from "@/types/reference";

export interface UserCreate {
  email: string;
  name?: string;
  password: string;
  source?: string;
  next?: string;
  /** A/B visitor cookie, sent explicitly: in dev the API is a different origin
   * so the cookie never reaches the backend by itself. */
  visitor_id?: string;
  /** Promo code from ?promote=, persisted server-side so it survives the
   * new-tab/new-device email-verification hop where localStorage cannot. */
  promo_code?: string;
  /** The setup code that makes the first account of an own server its owner's. */
  owner_code?: string;
}

export interface RegistrationStatusResponse {
  registration_enabled: boolean;
  owner_code_required: boolean;
}

/** What a local subscription can do (`UserResponse.local_ai_providers`). */
export type LocalAiCapability = "chat" | "search" | "image" | "video";

/** A local subscription provider the server offers ("claude", "Claude", ["chat", "search"]). */
export interface LocalAiProvider {
  key: string;
  name: string;
  capabilities: LocalAiCapability[];
  /** What turning it on gives, said under its switch in Settings. */
  description: string;
  /** How it is reached: a subscription signed in through its CLI (`bridge`), or an Ollama server the owner sets. */
  transport?: LocalAiTransport;
}

export interface UserResponse {
  /** Local adapter capability; no bridge probe. Omitted on older servers. */
  local_ai_available?: boolean;
  /** The providers offered, in toggle order; empty unless `local_ai_available`. */
  local_ai_providers?: LocalAiProvider[];
  /** Which providers the user turned on, by provider key. */
  local_subscriptions?: Partial<Record<string, boolean>>;
  /** The AI models they chose (`lib/savedModels`). Absent on older servers. */
  ai_models?: AiModels;
  id: string;
  email: string;
  name: string | null;
  avatar_url: string | null;
  /** The photo is the one they uploaded in Settings, not a sign-in provider's. */
  avatar_uploaded?: boolean;
  /** The interface language they chose; null: the browser's. Absent on older servers. */
  locale?: string | null;
  is_email_verified: boolean;
  /** An unverified X sign-up whose typed address may still be corrected. */
  can_change_email?: boolean;
  /** Unverified, and mail to the address hard-bounced. */
  email_bounced?: boolean;
  /** Works with its address unconfirmed, and the server can mail a link to confirm it. */
  email_confirmable?: boolean;
  is_admin: boolean;
  /** Sees what is still in a platform's app review, as an admin does (`registry.preview_access`). */
  is_app_reviewer?: boolean;
  has_password: boolean;
  has_connectors: boolean;
  status: "active" | "suspended" | "banned";
  status_reason: string | null;
  plan: string;
  /** How the plan was assigned: "system" (default), "manual" (set by hand), "stripe" (subscription). */
  plan_source: string;
  plan_started_at: string | null;
  /** True while billing is paused because the account is blocked (banned/suspended). */
  subscription_paused: boolean;
  /** Raw subscription status from the payment provider. Carried on the auth user only so the app shell can decide
   * whether to render the payment-issue banner without an extra request on every
   * page load; the banner's detail comes from GET /billing/payment-issue. */
  subscription_status: string | null;
  /** When the current dunning episode started; null when not in one. */
  past_due_since: string | null;
  /**
   * Entitlement, resolved server-side. Read it through `lib/access.ts` —
   * `accessState(user)` — never by comparing this string in a component.
   * Optional so a backend that predates the field degrades to the fallback
   * derivation rather than putting everyone in read-only mode.
   */
  access_state?: "active" | "trialing" | "lapsed";
  /** A new account whose app opens with its first trial or plan: until then it has /welcome alone. */
  awaits_first_plan?: boolean;
  /** ISO datetime a legacy grace window closes; null outside the grace cohort. */
  grace_deadline?: string | null;
  created_at: string;
  updated_at: string;
  /** Flags and scalars (`signup_welcome`, `start_setup_done`, …); an old account may still hold a retired goal list, which nothing reads. */
  onboarding_checklist: Record<string, string | number | boolean | string[]> | null;
  onboarding_completed_at: string | null;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  is_new_user?: boolean;
  requires_welcome?: boolean;
  /** The verification link dropped the account's only sign-in, its password: ask for a new one. */
  needs_password?: boolean;
}

export type BrowserHandoffSurface = "welcome" | "accounts";
export type BrowserHandoffPlatform =
  | "x"
  | "threads"
  | "bluesky"
  | "linkedin"
  | "instagram"
  | "facebook"
  | "youtube"
  | "pinterest"
  | "tiktok";

export interface BrowserHandoffCreateResponse {
  token: string;
  expiresIn: number;
  destination: string;
}

export interface BrowserHandoffExchangeResponse {
  accessToken: string;
  destination: string;
}

export interface GoogleAuthRequest {
  token: string;
  visitor_id?: string;
  next?: string;
  /** See UserCreate.promo_code — Google signups ride the same promo funnel. */
  promo_code?: string;
  /** The page's `?ref`: which tool or page the sign-up came from (users.signup_source). */
  source?: string;
}

export interface XAuthUrlResponse {
  auth_url: string;
  state: string;
}

/**
 * Outcome of an X sign-in. `email_required` means X had no address to give us —
 * no account exists yet, and `ticket` must be posted back with one.
 */
export interface XLoginResponse {
  status: "authenticated" | "email_required";
  access_token?: string | null;
  token_type?: string;
  is_new_user?: boolean;
  requires_welcome?: boolean;
  requires_email_verification?: boolean;
  next?: string | null;
  ticket?: string | null;
  x_username?: string | null;
  x_display_name?: string | null;
  x_avatar_url?: string | null;
}

export interface ForgotPasswordRequest {
  email: string;
}

export interface ResetPasswordRequest {
  token: string;
  password: string;
  password_confirm: string;
}

export interface UpdateProfileRequest {
  name?: string;
  locale?: Locale;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
  new_password_confirm: string;
}

export interface SetPasswordRequest {
  new_password: string;
  new_password_confirm: string;
}

export interface MessageResponse {
  message: string;
}

/**
 * Changing a password revokes every token the account had — including the one
 * that made the request — so the server issues a replacement inline. Storing it
 * is not optional: skip it and the user is signed out by changing their password.
 */
export interface ChangePasswordResponse extends MessageResponse {
  access_token: string;
  token_type?: string;
}
