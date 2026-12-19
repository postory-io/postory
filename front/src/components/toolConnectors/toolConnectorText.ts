import type { IntlShape } from "react-intl"

import { toast } from "sonner"

import { ApiError, isLimitError } from "@/services/api"

/** Settings → Connectors, and its OAuth callback page. */
export const TOOL_CONNECTORS_PATH = "/settings/connectors"
export const TOOL_CONNECTORS_CALLBACK_PATH = "/settings/connectors/callback"

/** Where the URL field's refusal goes in the custom dialog (else the form's own line). */
export const URL_ERROR_CODES = new Set([
  "tool_connector_url_invalid",
  "tool_connector_unsafe_url",
  "tool_connector_unreachable",
  "tool_connector_redirect_refused",
  "tool_connector_auth_unsupported",
  "tool_connector_resource_mismatch",
  "tool_connector_response_too_large",
])

/**
 * A refusal of the connectors API in plain words, by its `code` (`services/tool_connectors/errors.py`),
 * never by the server's sentence. An unknown code: the generic line.
 */
export function toolConnectorErrorText(err: unknown, intl: IntlShape): string {
  const code = err instanceof ApiError ? err.code : null
  switch (code) {
    case "tool_connector_limit_reached":
      return intl.formatMessage(
        { id: "tool_connectors.error.limit", defaultMessage: "You can connect up to {max} tools. Disconnect one to add another." },
        { max: Number((err as ApiError).body?.limit ?? 10) },
      )
    case "tool_connector_url_invalid":
      return intl.formatMessage({ id: "tool_connectors.error.url_invalid", defaultMessage: "Enter a full HTTPS address, like https://example.com/mcp." })
    case "tool_connector_unsafe_url":
      return intl.formatMessage({ id: "tool_connectors.error.unsafe_url", defaultMessage: "This address points to a private or local network. Use a public HTTPS server." })
    case "tool_connector_unreachable":
      return intl.formatMessage({ id: "tool_connectors.error.unreachable", defaultMessage: "We couldn’t reach this server. Check the address and try again." })
    case "tool_connector_redirect_refused":
      return intl.formatMessage({ id: "tool_connectors.error.redirect", defaultMessage: "This server redirects somewhere we can’t follow. Use its final address." })
    case "tool_connector_response_too_large":
      return intl.formatMessage({ id: "tool_connectors.error.too_large", defaultMessage: "This server sent more than we can read." })
    case "tool_connector_auth_unsupported":
      return intl.formatMessage({ id: "tool_connectors.error.auth_unsupported", defaultMessage: "This server doesn’t offer a sign-in we support. Add an API key instead." })
    case "tool_connector_resource_mismatch":
      return intl.formatMessage({ id: "tool_connectors.error.resource_mismatch", defaultMessage: "This server’s sign-in belongs to another address. Use the address its docs give." })
    case "tool_connector_registration_failed":
      return intl.formatMessage({ id: "tool_connectors.error.registration", defaultMessage: "This service didn’t let Postory sign in. Try again later." })
    case "tool_connector_oauth_state_invalid":
      return intl.formatMessage({ id: "tool_connectors.error.state", defaultMessage: "This sign-in link expired. Start the connect again." })
    case "tool_connector_issuer_mismatch":
    case "tool_connector_token_exchange_failed":
      return intl.formatMessage({ id: "tool_connectors.error.exchange", defaultMessage: "The sign-in didn’t finish. Start the connect again." })
    case "tool_connector_api_key_required":
      return intl.formatMessage({ id: "tool_connectors.error.api_key_required", defaultMessage: "Paste your API key to connect." })
    case "tool_connector_auth_rejected":
      return intl.formatMessage({ id: "tool_connectors.error.auth_rejected", defaultMessage: "The server refused this key. Check it and try again." })
    case "tool_connector_server_error":
      return intl.formatMessage({ id: "tool_connectors.error.server", defaultMessage: "The server answered with an error. Try again later." })
    case "tool_connector_not_found":
      return intl.formatMessage({ id: "tool_connectors.error.not_found", defaultMessage: "This connection is gone. Reload the page." })
    case "tool_connector_policy_locked":
      return intl.formatMessage({ id: "tool_connectors.error.policy_locked", defaultMessage: "This tool can delete data, so it always asks you first." })
    case "tool_connector_nothing_to_review":
      return intl.formatMessage({ id: "tool_connectors.error.nothing_to_review", defaultMessage: "There are no tool changes to review." })
    default:
      return intl.formatMessage({ id: "tool_connectors.error.generic", defaultMessage: "Something went wrong. Try again." })
  }
}

/** A refused action's toast; nothing where the plans opened for it. */
export function toolConnectorErrorToast(err: unknown, intl: IntlShape) {
  if (!isLimitError(err)) toast.error(toolConnectorErrorText(err, intl))
}
