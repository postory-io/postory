/**
 * Read a network's per-account settings JSON Schema (`GET /api/networks`,
 * built from the backend's pydantic models) into the fields the settings panel
 * renders. `x-postory-widget` picks a dedicated input, `x-postory-requires`
 * shows a field only when another holds a value (`community_id`,
 * `reply_gate=custom`, one of several: `post_type=event|offer`) or turns it off
 * with a reason code (`single_part`, `no_media`). `x-postory-input` is a text
 * field's input type (`url`, `datetime-local`). A nullable field (`X | None`,
 * `anyOf: [X, null]`: YouTube's privacy and "made for kids", no default) reads
 * as its `X`.
 */
import type { IntlShape } from "react-intl"
import { NETWORK_SETTING_WORDS } from "@/components/post/networkSettingsMessages"

export type SettingKind = "enum" | "boolean" | "multi" | "widget" | "text"

export interface SettingField {
  name: string
  kind: SettingKind
  /** Enum values (for `multi`, the allowed items). */
  options: string[]
  defaultValue: unknown
  widget: string | null
  requires: string[]
  title: string
  /** Required with no default (`x-postory-no-default`): the user must pick it. */
  noDefault: boolean
  /** A list's most items (`maxItems`); null: no cap. */
  maxItems: number | null
  /** What a text value, or each list item, must match whole (its `pattern`); null: any. */
  pattern: string | null
  /** A text value's most characters (`maxLength`); null: no cap. */
  maxLength: number | null
  /** A text field's input type (`x-postory-input`: `url`, `datetime-local`); null: plain text. */
  input: string | null
  /** Where an `account_choice` field's choices live (`x-postory-options`, `{connection_id}` in it). */
  optionsPath: string | null
  /** The field this one's value must come after (`x-postory-after`: an event's end, its start); null: none. */
  after: string | null
  /** Left unset, it takes the account's last choice (`x-postory-remembered`, `lastSettings.ts`). */
  remembered: boolean
}

/**
 * The cover of a network whose every post is a video (YouTube): it needs nothing else of the post, so a photo
 * beside the video is its cover. A cover that `requires` a video or a reel (Instagram, Telegram…) sits on a
 * network whose photos are posts of their own.
 */
export const isVideoOnlyCover = (field: Pick<SettingField, "widget" | "requires">) =>
  field.widget === "cover" && !field.requires.length

interface JsonSchemaProperty {
  type?: string
  enum?: string[]
  pattern?: string
  maxLength?: number
  items?: { enum?: string[]; pattern?: string }
  maxItems?: number
  anyOf?: JsonSchemaProperty[]
  default?: unknown
  title?: string
  "x-postory-widget"?: string
  "x-postory-requires"?: string[]
  "x-postory-no-default"?: boolean
  "x-postory-input"?: string
  "x-postory-options"?: string
  "x-postory-after"?: string
  "x-postory-remembered"?: boolean
}

/** Requirement codes that come from the post, not from another field. */
export interface SettingsContext {
  isThread: boolean
  hasMedia: boolean
  /** What an unset post type goes out as (`postTypeFor`): a field that needs one type reads it. */
  postType?: string
  /** Part 1 holds a video: a video's own setting (its cover, `requires` "video") shows only then. */
  hasVideo?: boolean
  /** The account's last choices are still being read: a field that takes them is not missing yet. */
  lastPending?: boolean
}

/** A nullable field's schema as its non-null branch, its own keys (default, hints) kept. */
function unwrapNullable(property: JsonSchemaProperty): JsonSchemaProperty {
  const branch = property.anyOf?.find((item) => item.type !== "null")
  if (!branch) return property
  const { anyOf: _anyOf, ...own } = property
  return { ...branch, ...own }
}

function kindOf(property: JsonSchemaProperty): SettingKind {
  if (property.enum?.length) return "enum"
  if (property.type === "boolean") return "boolean"
  if (property["x-postory-widget"]) return "widget"
  if (property.type === "array" && property.items?.enum?.length) return "multi"
  return "text"
}

/** The schema's fields, in the descriptor table's order (an unknown field last). */
export function settingFields(platform: string, schema: Record<string, unknown> | null | undefined): SettingField[] {
  const properties = (schema?.properties ?? {}) as Record<string, JsonSchemaProperty>
  const order = Object.keys(NETWORK_SETTING_WORDS)
  const rank = (name: string) => {
    const index = order.indexOf(`${platform}.${name}`)
    return index === -1 ? order.length : index
  }
  return Object.entries(properties)
    .map(([name, raw]) => [name, unwrapNullable(raw)] as const)
    .map(([name, property]) => ({
      name,
      kind: kindOf(property),
      options: property.enum ?? property.items?.enum ?? [],
      defaultValue: property.default ?? (property.type === "array" ? [] : null),
      widget: property["x-postory-widget"] ?? null,
      requires: property["x-postory-requires"] ?? [],
      title: property.title ?? name,
      noDefault: property["x-postory-no-default"] === true,
      maxItems: property.maxItems ?? null,
      pattern: property.pattern ?? property.items?.pattern ?? null,
      maxLength: property.maxLength ?? null,
      input: property["x-postory-input"] ?? null,
      optionsPath: property["x-postory-options"] ?? null,
      after: property["x-postory-after"] ?? null,
      remembered: property["x-postory-remembered"] === true,
    }))
    .sort((a, b) => rank(a.name) - rank(b.name))
}

/** A field's name as the panel shows it: its words, else the schema's title. */
export function settingFieldLabel(
  intl: Pick<IntlShape, "formatMessage">, platform: string, field: SettingField,
): string {
  const words = NETWORK_SETTING_WORDS[`${platform}.${field.name}`]
  return words ? intl.formatMessage(words.label) : field.title
}

/**
 * The fields the user must still pick (required with no default, still empty)
 * among those that show: the panel opens for them and each is an issue.
 */
export function missingChoices(
  platform: string,
  schema: Record<string, unknown> | null | undefined,
  values: Record<string, unknown>,
  context: SettingsContext,
): SettingField[] {
  const fields = settingFields(platform, schema)
  return fields.filter((field) => {
    if (!field.noDefault || (field.remembered && context.lastPending) || fieldState(field, fields, values, context).hidden) return false
    const value = fieldValue(field, values)
    return value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0)
  })
}

/**
 * A text field whose value breaks its schema's `pattern` (YouTube's title takes
 * no `<` or `>`), with the characters a "none of these" pattern (`^[^<>]*$`)
 * refuses, so the rule reads in words; or one not after the field it must
 * follow (`after`: an event's end before its start). The first among those that show.
 */
export function invalidSetting(
  platform: string,
  schema: Record<string, unknown> | null | undefined,
  values: Record<string, unknown>,
  context: SettingsContext,
): { field: SettingField; refused: string[] | null; after?: SettingField } | null {
  const fields = settingFields(platform, schema)
  for (const field of fields) {
    if (field.kind !== "text" || fieldState(field, fields, values, context).hidden) continue
    if (breaksPattern(field, fieldValue(field, values))) return { field, refused: refusedCharacters(field.pattern) }
    const before = notAfter(field, fields, values)
    if (before) return { field, refused: null, after: before }
  }
  return null
}

/**
 * The field `field` must come after when its value does not (both set; one
 * fixed-width date-time format orders as text, as the server compares them:
 * `connectors/google_business.settings_problem`); else null.
 */
export function notAfter(field: SettingField, fields: SettingField[], values: Record<string, unknown>): SettingField | null {
  const other = field.after ? fields.find((item) => item.name === field.after) : undefined
  if (!other) return null
  const value = fieldValue(field, values)
  const start = fieldValue(other, values)
  return typeof value === "string" && typeof start === "string" && value && start && value <= start ? other : null
}

/** Whether a text value breaks the field's `pattern` (an empty value never does). */
export function breaksPattern(field: SettingField, value: unknown): boolean {
  if (!field.pattern || typeof value !== "string" || value === "") return false
  try {
    return !new RegExp(field.pattern, "u").test(value)
  } catch {
    return false // a pattern JavaScript cannot read: the server still checks it
  }
}

/** The characters a "none of these" pattern (`^[^<>]*$`) refuses; else null. */
export function refusedCharacters(pattern: string | null): string[] | null {
  const match = pattern ? /^\^\[\^([^\]]+)\]\*\$$/.exec(pattern) : null
  return match ? Array.from(match[1].replace(/\\(.)/g, "$1")) : null
}

export function fieldValue(field: SettingField, values: Record<string, unknown>): unknown {
  const value = values[field.name]
  return value === undefined ? field.defaultValue : value
}

/**
 * Whether `field` shows, and the post-level requirement codes that keep it off.
 * A requirement naming another field (`community_id`) or a value of one
 * (`reply_gate=custom`) hides the field until it holds; so does `video` until
 * part 1 holds a video.
 */
export function fieldState(
  field: SettingField,
  fields: SettingField[],
  values: Record<string, unknown>,
  context: SettingsContext,
): { hidden: boolean; blockedBy: string[] } {
  const byName = new Map(fields.map((item) => [item.name, item]))
  let hidden = false
  const blockedBy: string[] = []
  for (const requirement of field.requires) {
    const [name, expected] = requirement.split("=")
    const other = byName.get(name)
    if (other) {
      const value = other.widget === "post_type" ? values[name] ?? context.postType ?? other.defaultValue : fieldValue(other, values)
      if (expected === undefined ? !value : !expected.split("|").includes(String(value))) hidden = true
    } else if (requirement === "video") {
      if (!context.hasVideo) hidden = true
    } else if ((requirement === "single_part" && context.isThread) || (requirement === "no_media" && context.hasMedia)) {
      blockedBy.push(requirement)
    }
  }
  return { hidden, blockedBy }
}

/**
 * The fields to change with `name := value`: a `multi` field that this change
 * reveals starts with its first item, as the backend refuses an empty one
 * (`reply_gate=custom` needs at least one group).
 */
export function changeWithDependents(
  fields: SettingField[],
  values: Record<string, unknown>,
  name: string,
  value: unknown,
): Record<string, unknown> {
  const patch: Record<string, unknown> = { [name]: value }
  for (const field of fields) {
    if (field.kind !== "multi" || !field.requires.includes(`${name}=${String(value)}`)) continue
    const current = fieldValue(field, values)
    if (!Array.isArray(current) || current.length === 0) patch[field.name] = field.options.slice(0, 1)
  }
  return patch
}

/** The fields holding something other than their default (the collapsed summary). */
export function changedFields(fields: SettingField[], values: Record<string, unknown>): SettingField[] {
  return fields.filter((field) => {
    const value = fieldValue(field, values)
    if (Array.isArray(value)) return value.length > 0
    return value !== field.defaultValue && !(value === "" && field.defaultValue === null)
  })
}

/**
 * What holds the post back in an account's settings, said under the account
 * (the issues list's "{network} {handle}:" prefix): a value its schema refuses
 * (YouTube's title: no < or >), else a field it must have and lacks — typed in
 * (a title) is added, a choice is chosen. Null when they are fine.
 */
export function settingIssue(
  intl: Pick<IntlShape, "formatMessage" | "formatList">,
  platform: string,
  schema: Record<string, unknown> | null | undefined,
  values: Record<string, unknown>,
  context: SettingsContext,
): string | null {
  const invalid = invalidSetting(platform, schema, values, context)
  if (!invalid) {
    const missing = missingChoices(platform, schema, values, context)[0]
    if (!missing) return null
    return missing.kind === "text"
      ? intl.formatMessage(
        { id: "composer.validation.setting_missing_text", defaultMessage: "add {field} in its settings" },
        { field: settingFieldLabel(intl, platform, missing) },
      )
      : intl.formatMessage(
        { id: "composer.validation.setting_missing", defaultMessage: "choose {field} in its settings" },
        { field: settingFieldLabel(intl, platform, missing) },
      )
  }
  const field = settingFieldLabel(intl, platform, invalid.field)
  if (invalid.after) return intl.formatMessage(
    { id: "composer.validation.setting_not_after", defaultMessage: "{field} must be after {other}" },
    { field, other: settingFieldLabel(intl, platform, invalid.after) },
  )
  return invalid.refused
    ? intl.formatMessage(
      { id: "composer.validation.setting_refused_chars", defaultMessage: "{field} can't contain {chars}" },
      { field, chars: intl.formatList(invalid.refused, { type: "disjunction" }) },
    )
    : intl.formatMessage(
      { id: "composer.validation.setting_invalid", defaultMessage: "{field} isn't valid" },
      { field },
    )
}
