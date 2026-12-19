/**
 * Credential-carrying URLs that only some editions serve, read by scrubSensitiveUrl.
 * This edition has none beyond the generic ones listed there.
 */

/** Extra query/fragment keys whose value is a credential. */
export const EDITION_SENSITIVE_KEYS: readonly string[] = [];

/** Extra path patterns whose last segment is a credential; each captures the prefix it keeps. */
export const EDITION_SENSITIVE_PATH_RES: readonly RegExp[] = [];
