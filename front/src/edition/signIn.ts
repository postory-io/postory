import { RUNTIME_CONFIG } from "./runtimeConfig";

/** The ways in beside an email address: each runs on this installation's own app at Google or X. */
export const GOOGLE_CLIENT_ID: string = RUNTIME_CONFIG.googleClientId;
export const GOOGLE_SIGN_IN: boolean = !!GOOGLE_CLIENT_ID;
export const X_SIGN_IN: boolean = !!RUNTIME_CONFIG.xClientId;
