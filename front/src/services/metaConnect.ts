import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/**
 * Meta's connect flows — Instagram (through a Facebook Page, or Instagram's own
 * login) and Facebook Pages. One callback for all three: it
 * either connects at once or hands back the candidates to pick from.
 */

/** Instagram's two ways in: Instagram's own login, or Facebook Login (a linked Page). */
export type InstagramAuthVariant = "instagram_login" | "facebook_login";

export type MetaAuthUrlResponse = components["schemas"]["MetaAuthUrlResponse"];
export type MetaCandidate = components["schemas"]["MetaCandidate"];
type MetaCallbackSelect = components["schemas"]["MetaCallbackSelect"];
export type MetaCallbackResponse = components["schemas"]["MetaCallbackConnected"] | MetaCallbackSelect;
/** Why a picker has nothing to offer. */
export type MetaEmptyReason = NonNullable<MetaCallbackSelect["empty_reason"]>;
export type MetaSelectResponse = components["schemas"]["MetaSelectResponse"];

/** The refusals the callback names by code (`ApiError.code`). */
export const META_ERROR = {
  permissionsDeclined: "meta_permissions_declined",
  stateInvalid: "meta_state_invalid",
  notProfessional: "meta_not_professional",
  networkNotAvailable: "network_not_available",
} as const;

export async function getInstagramAuthUrl(variant: InstagramAuthVariant): Promise<MetaAuthUrlResponse> {
  return apiRequest<MetaAuthUrlResponse>(`/api/accounts/instagram/auth-url?variant=${variant}`, {
    method: "GET",
  });
}

export async function getFacebookAuthUrl(): Promise<MetaAuthUrlResponse> {
  return apiRequest<MetaAuthUrlResponse>("/api/accounts/facebook/auth-url", { method: "GET" });
}

/** Spend the code: the state says which network and way it was for. */
export async function metaCallback(
  code: string,
  state: string,
  entryPoint?: string,
): Promise<MetaCallbackResponse> {
  return apiRequest<MetaCallbackResponse>("/api/accounts/meta/callback", {
    method: "POST",
    body: { code, state, entry_point: entryPoint },
  });
}

/** Connect the picked candidates of a callback's grant. */
export async function metaSelect(grantId: string, ids: readonly string[]): Promise<MetaSelectResponse> {
  return apiRequest<MetaSelectResponse>("/api/accounts/meta/select", {
    method: "POST",
    body: { grant_id: grantId, ids },
  });
}

export type MetaDataDeletionStatus = components["schemas"]["MetaDataDeletionStatusResponse"]["status"];

/** Whether a /data-deletion confirmation code is one Postory answered (public, no login). */
export async function getMetaDataDeletionStatus(code: string): Promise<MetaDataDeletionStatus> {
  const body = await apiRequest<components["schemas"]["MetaDataDeletionStatusResponse"]>(
    `/api/meta/data-deletion/status?code=${encodeURIComponent(code)}`,
    { skipAuth: true },
  );
  return body.status;
}
