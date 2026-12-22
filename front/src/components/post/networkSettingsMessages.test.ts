import { describe, expect, it } from "vitest"
import en from "@/locales/en.json"
import type { NetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { describeCrossStack, readContract } from "@/test/support/backend"
import { NETWORK_SETTING_WORDS, PANEL_WORDS, REQUIREMENT_WORDS } from "./networkSettingsMessages"

const descriptors = [
  ...Object.values(NETWORK_SETTING_WORDS).flatMap((words) => [
    words.label, ...(words.help ? [words.help] : []), ...Object.values(words.options ?? {}),
  ]),
  ...Object.values(REQUIREMENT_WORDS),
  ...Object.values(PANEL_WORDS),
]

/** Every `<platform>.<field>` and enum value a catalog's settings schemas declare, but the ones the
 *  creator picks on TikTok's review screen alone (`x-postory-creator-preview`): it has their words. */
function schemaCodes(catalog: NetworksCatalog): { fields: string[]; options: string[] } {
  const fields: string[] = []
  const options: string[] = []
  for (const network of catalog.networks) {
    const properties = (network.settings_schema.properties ?? {}) as Record<
      string, { enum?: string[]; items?: { enum?: string[] }; "x-postory-creator-preview"?: boolean }
    >
    for (const [name, property] of Object.entries(properties)) {
      if (property["x-postory-creator-preview"]) continue
      fields.push(`${network.platform}.${name}`)
      for (const value of property.enum ?? property.items?.enum ?? []) options.push(`${network.platform}.${name}=${value}`)
    }
  }
  return { fields, options }
}

function missingWords(catalog: NetworksCatalog): string[] {
  const { fields, options } = schemaCodes(catalog)
  return [
    ...fields.filter((key) => !NETWORK_SETTING_WORDS[key]),
    ...options.filter((code) => {
      const [key, value] = code.split("=")
      return !NETWORK_SETTING_WORDS[key]?.options?.[value]
    }),
  ]
}

describe("network settings words", () => {
  // English only: uk falls back to en, so no uk key is required.
  it("every descriptor resolves in en, with its default as the en text", () => {
    for (const descriptor of descriptors) {
      const id = descriptor.id as keyof typeof en
      expect(en[id], String(id)).toBe(descriptor.defaultMessage)
    }
  })

  it("names every settings field and option of the test catalog", () => {
    expect(missingWords(networksCatalog())).toEqual([])
  })
})

// The parity of codes, through back/contracts/networks.json: the front
// holds no limit number, so what must not drift is the catalog its tests use and
// the words it has for each field and option the backend can declare.
describeCrossStack("network registry ↔ back/contracts/networks.json", () => {
  it("the test catalog is the backend's frozen /api/networks body", () => {
    expect(networksCatalog()).toEqual(readContract<NetworksCatalog>("networks"))
  })

  it("every settings field and enum value the backend declares has its words", () => {
    expect(missingWords(readContract<NetworksCatalog>("networks"))).toEqual([])
  })
})
