"use client"

import { useContext } from "react"
import { IntlContext, type MessageDescriptor } from "react-intl"

/**
 * `formatMessage` for the ui primitives, which can render outside an
 * IntlProvider (isolated tests, error boundaries above the provider). `useIntl`
 * throws there; this falls back to the descriptor's English `defaultMessage`.
 */
export function useUiMessage(): (descriptor: MessageDescriptor & { defaultMessage: string }) => string {
  const intl = useContext(IntlContext)
  return (descriptor) => (intl ? intl.formatMessage(descriptor) : descriptor.defaultMessage)
}
