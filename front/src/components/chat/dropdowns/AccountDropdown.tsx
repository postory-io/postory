"use client"

import Link from "next/link"
import { User, UserX, ChevronDown } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { AccountIdentity, PlatformAvatar } from "@/components/ui/platform-avatar"
import type { ConnectorResponse } from "@/types/connector"
import { cloudLines } from "@/lib/cloudLines";

interface AccountDropdownProps {
  connectors: ConnectorResponse[]
  selectedConnectionId: string | null
  onSelect: (id: string | null) => void
  disabled?: boolean
  compact?: boolean
  /** Label for the "no specific account selected" option (and the trigger). */
  allLabel?: string
  /** Optional trigger wording; the unselected menu option keeps allLabel. */
  triggerLabel?: string
  /**
   * When true, show a "No account" option (value `"none"`) at the end — used by
   * filters to surface items that have no account assigned. Only rendered when
   * there is more than one connector.
   */
  allowNoAccount?: boolean
}

export function AccountDropdown({
  connectors,
  selectedConnectionId,
  onSelect,
  disabled = false,
  compact = false,
  allLabel: allLabelProp,
  triggerLabel: triggerLabelProp,
  allowNoAccount = false,
}: AccountDropdownProps) {
  // Every surface's words, in the viewer's language. English reads exactly as
  // before, so the posts toolbar is unchanged for an English viewer.
  const intl = useIntl()
  const allLabel =
    allLabelProp ?? intl.formatMessage({ id: "chat_accounts.all", defaultMessage: "Channels" })
  const triggerLabel = triggerLabelProp ?? allLabel
  const noAccountLabel = intl.formatMessage({ id: "chat_accounts.none", defaultMessage: "No channel" })
  // Accounts suspended by the plan cap can't be posted from — hide them from the
  // picker (the backend rejects them too). The selected-label lookup still uses the
  // full list so a previously-selected account keeps rendering its label.
  const selectableConnectors = connectors.filter((c) => !c.suspended)
  const suspendedCount = connectors.length - selectableConnectors.length
  const selected = connectors.find((c) => c.id === selectedConnectionId) ?? null
  const isNoAccount = selectedConnectionId === "none"
  const showNoAccountOption = allowNoAccount && selectableConnectors.length > 1

  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        {/* Compact is icon-only — an avatar or a glyph and nothing else — so the
            button has no accessible name at 390px unless we give it one. The
            name is `allLabel`, the very words the wide trigger shows, so a
            screen reader and a sighted user are told the same thing and the
            visible label is never contradicted (WCAG 2.5.3). Wide keeps its
            text and takes no aria-label: the posts toolbar is unchanged. */}
        <Button
          variant="outline"
          size="sm"
          className="gap-2 min-w-0 w-fit"
          disabled={disabled}
          aria-label={compact ? triggerLabel : undefined}
        >
          {selected ? (
            // The platform rides the avatar as a badge, so the trigger stays
            // one glyph wide however many platforms are connected.
            compact ? (
              <PlatformAvatar
                platform={selected.platform}
                avatarUrl={selected.platform_avatar_url}
                username={selected.platform_username}
                displayName={selected.platform_display_name}
                size={18}
              />
            ) : (
              <AccountIdentity
                platform={selected.platform}
                avatarUrl={selected.platform_avatar_url}
                username={selected.platform_username}
                displayName={selected.platform_display_name}
                verifiedType={selected.verified_type}
                size={18}
                labelClassName="text-inherit font-normal"
              />
            )
          ) : (
            <>
              {isNoAccount ? (
                <UserX className="size-4 shrink-0" />
              ) : (
                <User className="size-4 shrink-0" />
              )}
              {!compact && (
                <span className="truncate">{isNoAccount ? noAccountLabel : triggerLabel}</span>
              )}
            </>
          )}
          {!compact && <ChevronDown className="size-3 shrink-0" />}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent
        title={intl.formatMessage({ id: "chat_accounts.title", defaultMessage: "Select Channel" })}
        align="start"
        className="w-64"
      >
        <ResponsiveDropdownItem
          onClick={() => onSelect(null)}
          selected={selectedConnectionId === null}
        >
          <User className="size-4" />
          {allLabel}
        </ResponsiveDropdownItem>
        {selectableConnectors.map((connector) => (
          <ResponsiveDropdownItem
            key={connector.id}
            onClick={() => onSelect(connector.id)}
            selected={selectedConnectionId === connector.id}
          >
            <AccountIdentity
              platform={connector.platform}
              avatarUrl={connector.platform_avatar_url}
              username={connector.platform_username}
              displayName={connector.platform_display_name}
              verifiedType={connector.verified_type}
              size={20}
            />
          </ResponsiveDropdownItem>
        ))}
        {showNoAccountOption && (
          <ResponsiveDropdownItem
            onClick={() => onSelect("none")}
            selected={isNoAccount}
          >
            <UserX className="size-4" />
            {noAccountLabel}
          </ResponsiveDropdownItem>
        )}
        {suspendedCount > 0 && cloudLines.channelsHidden && (
          <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
            {cloudLines.channelsHidden(intl.formatMessage, suspendedCount)}{" "}
            <Link href="/settings/channels" className="text-primary underline hover:text-primary/80">
              {intl.formatMessage({ id: "chat_accounts.manage", defaultMessage: "Manage in Channels" })}
            </Link>
          </p>
        )}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
