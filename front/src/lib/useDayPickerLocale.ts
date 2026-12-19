import { useEffect, useState } from "react"
import type { DayPickerLocale } from "react-day-picker"

import type { Locale } from "@/lib/i18n/config"
import { useLocale } from "@/components/i18n/useSiteText"

/** react-day-picker's words per language, each loaded by its own readers; English is its default. */
const LOADERS: Record<Exclude<Locale, "en">, () => Promise<DayPickerLocale>> = {
  es: () => import("react-day-picker/locale/es").then((m) => m.es),
  de: () => import("react-day-picker/locale/de").then((m) => m.de),
  fr: () => import("react-day-picker/locale/fr").then((m) => m.fr),
  it: () => import("react-day-picker/locale/it").then((m) => m.it),
  pt: () => import("react-day-picker/locale/pt-BR").then((m) => m.ptBR),
  nl: () => import("react-day-picker/locale/nl").then((m) => m.nl),
  pl: () => import("react-day-picker/locale/pl").then((m) => m.pl),
  cs: () => import("react-day-picker/locale/cs").then((m) => m.cs),
  uk: () => import("react-day-picker/locale/uk").then((m) => m.uk),
  ru: () => import("react-day-picker/locale/ru").then((m) => m.ru),
  tr: () => import("react-day-picker/locale/tr").then((m) => m.tr),
  he: () => import("react-day-picker/locale/he").then((m) => m.he),
  ar: () => import("react-day-picker/locale/ar").then((m) => m.ar),
  id: () => import("react-day-picker/locale/id").then((m) => m.id),
  vi: () => import("react-day-picker/locale/vi").then((m) => m.vi),
  th: () => import("react-day-picker/locale/th").then((m) => m.th),
  zh: () => import("react-day-picker/locale/zh-CN").then((m) => m.zhCN),
  ja: () => import("react-day-picker/locale/ja").then((m) => m.ja),
  ko: () => import("react-day-picker/locale/ko").then((m) => m.ko),
}

/** The calendar's month and day names in the interface language: undefined (English) until they load. */
export function useDayPickerLocale(): DayPickerLocale | undefined {
  const locale = useLocale()
  const [loaded, setLoaded] = useState<{ locale: Locale; words: DayPickerLocale } | null>(null)
  useEffect(() => {
    if (locale === "en") return
    let mounted = true
    LOADERS[locale]().then(
      (words) => {
        if (mounted) setLoaded({ locale, words })
      },
      () => undefined,
    )
    return () => {
      mounted = false
    }
  }, [locale])
  return loaded?.locale === locale ? loaded.words : undefined
}
