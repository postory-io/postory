"use client"

import { useId, useState, type ComponentType, type ReactNode } from "react"
import { ChevronDown } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { YouTubeSettingsNote } from "@/components/connectors/YouTubeLegalNote"
import { AccountChoiceSelect, choicesPath, useChoiceLabel } from "@/components/post/AccountChoiceSelect"
import { CoverSettingInput } from "@/components/post/CoverSettingInput"
import { FrameCover } from "@/components/post/TikTokCoverInput"
import { postTypeLabel } from "@/components/post/postTypeIssues"
import { SELECT_TRIGGER, SettingRow, SettingRows, SettingTextInput } from "@/components/post/settingsForm"
import { TikTokSettings } from "@/components/post/TikTokSettings"
import { extractCommunityId, sanitizeTopic } from "@/components/post/topicAndCommunity"
import { UsernamesInput } from "@/components/post/UsernamesInput"
import { Checkbox } from "@/components/ui/checkbox"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Hint } from "@/components/ui/tooltip"
import { Switch } from "@/components/ui/switch"
import { AccountIdentity } from "@/components/ui/platform-avatar"
import { useNetworks } from "@/contexts/NetworksContext"
import { postTypeFor, postTypes, settingsSchema } from "@/lib/networkLimits"
import { cn } from "@/lib/utils"
import type { ConnectorResponse } from "@/types/connector"
import { NETWORK_SETTING_WORDS, PANEL_WORDS, REQUIREMENT_WORDS } from "@/components/post/networkSettingsMessages"
import { accountLabel } from "@/lib/platformNames"
import type { MediaKind, PostMedia } from "@/types/post"
import {
  breaksPattern,
  changeWithDependents,
  missingChoices,
  notAfter,
  settingFieldLabel,
  changedFields,
  fieldState,
  fieldValue,
  isVideoOnlyCover,
  settingFields,
  type SettingField,
  type SettingsContext,
} from "@/components/post/networkSettingsSchema"

interface NetworkSettingsPanelProps {
  connector: ConnectorResponse
  /** The account's settings by their schema names (`reply_settings`, `topic_tag`, …). */
  values: Record<string, unknown>
  /** One or more fields to set; null returns a field to its network's default. */
  onChange: (patch: Record<string, unknown>) => void
  context: SettingsContext
  /** Fields another control already shows (the single-account bar's topic and community). */
  hiddenFields?: ReadonlySet<string>
  /** Fields shown but fixed (a published delivery's post type: it went out as one). */
  lockedFields?: ReadonlySet<string>
  /** Part 1's attachments: what an unset post type follows (Instagram's 2+ a carousel). */
  itemCount?: number
  mediaKind?: MediaKind
  /** Part 1's attachments themselves (TikTok's cover is one of them). */
  media?: PostMedia[]
  defaultOpen?: boolean
  /** Bumped to open the panel (an issue sends the user to a field inside it). */
  openRequest?: number
  /** More of this account's settings below the schema's (its comment, its finisher). */
  children?: ReactNode
  /** Header words for what `children` holds that differs from the defaults. */
  extraSummary?: string[]
}

function fieldLabel(intl: IntlShape, platform: string, field: SettingField): string {
  return settingFieldLabel(intl, platform, field)
}

function optionLabel(intl: IntlShape, platform: string, field: SettingField, option: string): string {
  const words = NETWORK_SETTING_WORDS[`${platform}.${field.name}`]?.options?.[option]
  return words ? intl.formatMessage(words) : option
}

/** The fields TikTok's own block draws together (`TikTokSettings`): what one allows depends on the others and the account. */
const TIKTOK_WIDGETS = "tiktok_"

/** A network's own line under its settings: what its API's policies have us say where a post is made. */
const PANEL_NOTES: Partial<Record<string, ComponentType>> = { youtube: YouTubeSettingsNote }

function panelTitle(intl: IntlShape, platform: string): string {
  const words = PANEL_WORDS[platform as keyof typeof PANEL_WORDS] ?? PANEL_WORDS.generic
  return intl.formatMessage(words)
}

/**
 * One account's network settings, generated from its network's settings JSON
 * Schema, in one form on every network (`settingsForm`): a row per field, its
 * label, its control, a one-line hint. An enum (and the post type) is a select,
 * a boolean a switch (one with no default a Yes/No select), an enum list a set
 * of checkboxes, a list of names chips, the rest a text field. A collapsed
 * block; its header names what differs from the network's defaults.
 */
export function NetworkSettingsPanel({
  connector, values, onChange, context: given, hiddenFields, lockedFields, itemCount = 0, mediaKind, media = [], defaultOpen = false, children,
  extraSummary = [], openRequest = 0,
}: NetworkSettingsPanelProps) {
  const intl = useIntl()
  useNetworks()
  const [open, setOpen] = useState(defaultOpen)
  // Asked open from outside (an issue that lives in here): each new request opens it.
  const [handledRequest, setHandledRequest] = useState(openRequest)
  const [autoOpenedFor, setAutoOpenedFor] = useState<string | null>(null)
  if (openRequest !== handledRequest) {
    setHandledRequest(openRequest)
    if (openRequest > 0) setOpen(true)
  }
  const platform = connector.platform
  const Note = PANEL_NOTES[platform]
  const fields = settingFields(platform, settingsSchema(platform))
  const goesOutAs = postTypeFor(platform, values.post_type, itemCount, mediaKind)?.id
  const context = { ...given, postType: goesOutAs, hasVideo: mediaKind === "video" || media.some((item) => item.mediaType === "video") }
  const shown = fields.filter((field) => !hiddenFields?.has(field.name))
  const visible = shown.filter((field) => !fieldState(field, fields, values, context).hidden)
  // A field the user must pick (no default) opens the block, once per account.
  const missing = missingChoices(platform, settingsSchema(platform), values, context)
    .filter((field) => !hiddenFields?.has(field.name))
  if (missing.length > 0 && autoOpenedFor !== connector.id) {
    setAutoOpenedFor(connector.id)
    setOpen(true)
  }
  // An account choice (a Pinterest board) shows by its name once its list loads.
  // The post's own title (catalog `title_field`: a YouTube video's, a Pin's) is the block's first row.
  const headlineField = postTypes(platform).find((type) => type.title_field)?.title_field ?? null
  visible.sort((a, b) => Number(b.name === headlineField) - Number(a.name === headlineField))
  const choiceField = visible.find((field) => field.widget === "account_choice" && field.optionsPath)
  const choiceLabel = useChoiceLabel(
    choiceField?.optionsPath ? choicesPath(choiceField.optionsPath, connector.id) : null,
    choiceField ? values[choiceField.name] : null,
  )
  if (visible.length === 0 && !children) return null
  const summary = changedFields(visible, values).map((field) => {
    const value = fieldValue(field, values)
    if (field.widget === "post_type") {
      const type = postTypeFor(platform, value, itemCount, mediaKind)
      return type ? postTypeLabel(intl, platform, type) : String(value)
    }
    if (field.widget === "usernames" && Array.isArray(value)) return value.map((name) => `@${String(name)}`).join(", ")
    if (field.widget === "tags" && Array.isArray(value)) return value.map(String).join(", ")
    if (field.widget === "cover" || field.widget === "cover_frame" || field.widget === "tiktok_cover") return intl.formatMessage({ id: "posts.platform_settings.cover_set", defaultMessage: "Cover set" })
    if (field === choiceField) return choiceLabel ?? String(value)
    if (field.kind === "enum") return `${fieldLabel(intl, platform, field)}: ${optionLabel(intl, platform, field, String(value))}`
    if (field.kind === "multi" && Array.isArray(value)) {
      return value.map((item) => optionLabel(intl, platform, field, String(item))).join(", ")
    }
    if (field.kind === "boolean" && field.noDefault) {
      return `${fieldLabel(intl, platform, field)}: ${optionLabel(intl, platform, field, String(value))}`
    }
    if (field.kind === "boolean") {
      const label = fieldLabel(intl, platform, field)
      return value
        ? intl.formatMessage({ id: "posts.platform_settings.summary_on", defaultMessage: "{label}: on" }, { label })
        : intl.formatMessage({ id: "posts.platform_settings.summary_off", defaultMessage: "{label}: off" }, { label })
    }
    return String(value)
  }).concat(extraSummary)
  const set = (name: string, value: unknown) => onChange(changeWithDependents(fields, values, name, value))
  // The account as a sentence names it ("@name", a Page bare: the catalog's prefix;
  // a private Telegram channel with no @username by its title ).
  const username = accountLabel(connector)

  return (
    <section
      aria-label={intl.formatMessage(
        { id: "posts.platform_settings.section_label", defaultMessage: "Publishing settings for {username}" },
        { username },
      )}
      data-testid="network-settings-panel"
      data-platform={platform}
      data-connection-id={connector.id}
      data-missing-field={missing[0]?.name}
      // Escape in here is the field's own (a text field leaves, a board form
      // closes): the composer reads this mark and never offers to discard the
      // post (Escape in a YouTube title opened "Discard post?").
      data-escape-local=""
      onKeyDown={(event) => {
        // A control that handled its own Escape (an edit put back) stops it first.
        if (event.key !== "Escape" || !(event.target instanceof HTMLElement)) return
        // Only a control in this block: a select's list is portaled out and closes itself.
        if (event.currentTarget.contains(event.target)) event.target.blur()
      }}
      className="rounded-lg border border-border bg-muted/20"
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full min-w-0 items-center gap-2 px-3 py-2 text-left pointer-coarse:min-h-11"
      >
        <AccountIdentity
          platform={platform}
          avatarUrl={connector.platform_avatar_url}
          username={connector.platform_username}
          displayName={connector.platform_display_name}
          verifiedType={connector.verified_type}
          size={20}
          containerClassName="max-w-[45%]"
        />
        {/* What is set when it differs from the defaults; else what the row is. */}
        {summary.length > 0 ? (
          <Hint content={summary.join(" · ")} clipped tapToOpen={false}>
            <span className="min-w-0 flex-1 truncate text-xs text-foreground">
              {summary.join(" · ")}
            </span>
          </Hint>
        ) : (
          <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">{panelTitle(intl, platform)}</span>
        )}
        <ChevronDown className={cn("size-3.5 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <SettingRows className="border-t border-border/60 px-3 py-3">
          {visible.filter((field) => !field.widget?.startsWith(TIKTOK_WIDGETS)).map((field) => (
            <SettingControl
              key={field.name}
              intl={intl}
              platform={platform}
              username={username}
              connectionId={connector.id}
              field={field}
              // An unset post type is no default: the media decide it (`postTypeFor`).
              value={field.widget === "post_type" ? values[field.name] : fieldValue(field, values)}
              itemCount={itemCount}
              mediaKind={mediaKind}
              ghost={Boolean(values.is_ghost)}
              isThread={context.isThread}
              blockedBy={fieldState(field, fields, values, context).blockedBy}
              locked={lockedFields?.has(field.name) ?? false}
              outOfOrder={!!notAfter(field, fields, values)}
              media={media}
              onSet={(value) => set(field.name, value)}
            />
          ))}
          {platform === "tiktok" && (
            <TikTokSettings
              connectionId={connector.id}
              values={values}
              onChange={onChange}
              media={media}
              photo={goesOutAs === "photo"}
              disabled={lockedFields?.has("privacy_level") ?? false}
            />
          )}
          {children}
          {Note && <Note />}
        </SettingRows>
      )}
    </section>
  )
}

interface SettingControlProps {
  intl: IntlShape
  platform: string
  username: string
  connectionId: string
  field: SettingField
  value: unknown
  itemCount: number
  mediaKind?: MediaKind
  ghost: boolean
  /** The post is a thread: a first-part-only field says so. */
  isThread: boolean
  blockedBy: string[]
  locked: boolean
  /** Not after the field it must follow (an event's end before its start). */
  outOfOrder?: boolean
  /** Part 1's attachments: a cover frame is picked over its video, a cover picture drawn in its shape. */
  media?: PostMedia[]
  onSet: (value: unknown) => void
}

/** The help that only matters in a thread ("set on the first post"): said only there. */
const THREAD_ONLY_HELP = "posts.platform_settings.first_part_help"

function SettingControl({ intl, platform, username, connectionId, field, value, itemCount, mediaKind, ghost, isThread, blockedBy, locked, outOfOrder = false, media = [], onSet }: SettingControlProps) {
  const label = fieldLabel(intl, platform, field)
  // The row's label focuses (or flips) its control; a group of checkboxes has none to point at.
  const id = useId()
  const words = NETWORK_SETTING_WORDS[`${platform}.${field.name}`]
  const reason = blockedBy.length ? intl.formatMessage(REQUIREMENT_WORDS[blockedBy[0]] ?? REQUIREMENT_WORDS.single_part) : null
  const help = words?.help && (words.help.id !== THREAD_ONLY_HELP || isThread) ? intl.formatMessage(words.help) : null
  // A YouTube post whose photo beside the video is its cover (posts made before the setting):
  // that photo goes to every ticked channel, so the Cover row says to set it here instead.
  const legacyCover = isVideoOnlyCover(field) && !value && itemCount > 1
    ? intl.formatMessage({ id: "posts.platform_settings.cover_legacy_help", defaultMessage: "Your post's photo is the cover for now and goes to every channel — set one here instead." })
    : null
  const hint = reason ?? legacyCover ?? help
  const disabled = blockedBy.length > 0 || locked
  const required = field.noDefault
  const choose = intl.formatMessage({ id: "posts.platform_settings.choose", defaultMessage: "Choose…" })
  const empty = value === null || value === undefined || value === ""
  let control: React.ReactNode

  // One select for every one-of-many choice: an enum, the post type, a yes/no with no default.
  const select = (current: string, options: { value: string; label: string }[], set: (next: string) => void) => (
    <Select value={current} disabled={disabled} onValueChange={set}>
      <SelectTrigger
        id={id}
        size="sm"
        aria-label={label}
        // Required with no default and not picked yet: the user must choose.
        aria-invalid={(required && empty) || undefined}
        aria-required={required || undefined}
        className={SELECT_TRIGGER}
      >
        {/* Controlled from the start: "" is Radix's placeholder ("Choose…"), never a picked value. */}
        <SelectValue placeholder={choose} />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value} className="text-[13px]">{option.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  )

  if (field.widget === "post_type") {
    const types = postTypes(platform)
    // A network with one kind of post has nothing to pick.
    if (types.length < 2) return null
    control = select(
      postTypeFor(platform, value, itemCount, mediaKind)?.id ?? "",
      types.map((type) => ({ value: type.id, label: postTypeLabel(intl, platform, type) })),
      onSet,
    )
  } else if (field.widget === "usernames" || field.widget === "tags") {
    control = (
      <UsernamesInput
        value={Array.isArray(value) ? value.map(String) : []}
        onChange={onSet}
        max={field.maxItems ?? Number.POSITIVE_INFINITY}
        pattern={field.pattern}
        label={label}
        disabled={disabled}
        variant={field.widget}
      />
    )
  } else if (field.widget === "account_choice" && field.optionsPath) {
    control = (
      <AccountChoiceSelect
        path={choicesPath(field.optionsPath, connectionId)}
        label={label}
        value={typeof value === "string" && value ? value : null}
        required={field.noDefault}
        disabled={disabled}
        onChange={onSet}
      />
    )
  } else if (field.widget === "cover") {
    const video = media.find((item) => item.mediaType === "video")
    control = (
      <CoverSettingInput
        value={typeof value === "string" && value ? value : null}
        onChange={onSet}
        label={label}
        platform={platform}
        vertical={video?.width && video.height ? video.height > video.width : platform === "instagram"}
        disabled={disabled}
      />
    )
  } else if (field.widget === "cover_frame") {
    const video = media.find((item) => item.mediaType === "video")
    if (!video) return null
    control = (
      <FrameCover key={video.id} item={video} value={typeof value === "number" ? value : 0} onChange={onSet} disabled={disabled} />
    )
  } else if (field.widget === "topic_tag") {
    control = (
      <SettingTextInput
        id={id}
        value={typeof value === "string" ? value : ""}
        onChange={onSet}
        sanitize={sanitizeTopic}
        commit={(draft) => draft.trim() || null}
        label={label}
        placeholder={intl.formatMessage({ id: "posts.card.topic_placeholder", defaultMessage: "Add a topic" })}
        // A ghost post carries no topic (Threads refuses it).
        disabled={disabled || ghost}
      />
    )
  } else if (field.kind === "widget") {
    // X's Community: a pasted link is read into its id.
    control = (
      <SettingTextInput
        id={id}
        value={typeof value === "string" ? value : ""}
        onChange={onSet}
        sanitize={(raw) => raw.slice(0, 50)}
        commit={(draft) => extractCommunityId(draft) || null}
        label={label}
        placeholder={intl.formatMessage({ id: "posts.card.community_placeholder", defaultMessage: "Paste community URL or ID" })}
        disabled={disabled}
      />
    )
  } else if (field.kind === "boolean" && !field.noDefault) {
    control = (
      <Switch
        id={id}
        aria-label={field.name === "is_ghost"
          ? intl.formatMessage({ id: "posts.platform_settings.ghost_for", defaultMessage: "Ghost post for {username}" }, { username })
          : label}
        checked={Boolean(value)}
        disabled={disabled}
        onCheckedChange={(checked) => onSet(checked === true)}
      />
    )
  } else if (field.kind === "enum" || (field.kind === "boolean" && field.noDefault)) {
    // A yes/no the user must answer (no default, YouTube's "made for kids") is a
    // choice, not a switch: off would read as an answer.
    const isBoolean = field.kind === "boolean"
    const options = isBoolean ? ["true", "false"] : field.options
    control = select(
      String(value ?? field.defaultValue ?? ""),
      options.map((option) => ({ value: option, label: optionLabel(intl, platform, field, option) })),
      (next) => onSet(isBoolean ? next === "true" : next),
    )
  } else if (field.kind === "multi") {
    const selected = Array.isArray(value) ? value.map(String) : []
    control = (
      <fieldset className="flex min-h-9 flex-wrap items-center gap-x-4 gap-y-1">
        <legend className="sr-only">{label}</legend>
        {field.options.map((option) => {
          const checked = selected.includes(option)
          return (
            <label key={option} className="flex h-9 items-center gap-2 text-[13px] text-foreground">
              <Checkbox
                checked={checked}
                // The last one stays: an empty group is refused by the network.
                disabled={disabled || (checked && selected.length === 1)}
                onCheckedChange={(next) => onSet(next === true
                  ? field.options.filter((item) => item === option || selected.includes(item))
                  : selected.filter((item) => item !== option))}
                className="size-4"
              />
              {optionLabel(intl, platform, field, option)}
            </label>
          )
        })}
      </fieldset>
    )
  } else {
    // A value its schema's pattern refuses, or a required one left empty, is marked here;
    // the composer's issue line names the rule.
    control = (
      <SettingTextInput
        id={id}
        value={typeof value === "string" ? value : ""}
        onChange={onSet}
        type={field.input ?? "text"}
        maxLength={field.maxLength}
        label={label}
        required={required}
        invalid={breaksPattern(field, value) || outOfOrder || (required && !value)}
        disabled={disabled}
      />
    )
  }
  return (
    <SettingRow
      label={label}
      // Text, select and switch take the label's click; chips, a board and checkboxes have their own.
      htmlFor={field.kind === "multi" || field.widget === "usernames" || field.widget === "tags" || field.widget === "account_choice" || field.widget === "cover" || field.widget === "cover_frame" ? undefined : id}
      required={required}
      hint={hint}
      data-field={field.name}
    >
      {control}
    </SettingRow>
  )
}
