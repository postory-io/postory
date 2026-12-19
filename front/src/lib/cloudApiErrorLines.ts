import type { MessageDescriptor } from "react-intl";

/**
 * The server's billing refusals by `code`: a plan bought or changed, a payment, a storage or channel renewal. A server
 * of one's own sells none, so here there are none; the words are the cloud's half at this path. Apart from
 * `cloudLines.ts` because a public page reaches `apiErrorCodes.API_ERROR_LINES`, which takes these in.
 */
export const CLOUD_API_ERROR_LINES: Readonly<Record<string, MessageDescriptor>> = {};
