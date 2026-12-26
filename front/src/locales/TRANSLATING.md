# Translating Postory

English is the source; nineteen languages follow it (`LOCALES` in `src/lib/i18n/config.ts`). Two stores, `<lang>` the code:

| Text | English lives in | Translation | Used by |
|---|---|---|---|
| The app (signed-in pages, sign-in, settings, shared billing and dialogs) | `locales/en.json`, by key | `locales/<lang>.json` | react-intl: `formatMessage({ id, defaultMessage })` |
| The public site (home, features, tools, header, footer…) | the page or its `content.ts` | `cloud/locales/site/<lang>/<area>.json`: English line → translation | `siteText()` on the server, `useSiteText()` in a client component |

`node scripts/i18n.mjs` (run in `front/`) lists what is missing (`todo`), puts finished lines in (`put`) and checks
everything (`check`). Never edit the JSON by hand for more than a line or two.
`locales/public/` is written by the script (`public`, and by each build): the lines a public page loads in the browser.
`public/en.json` is the English of every page; the whole `en.json` comes with `<AppText>`, which every app layout has.
The few sentences the server itself writes for the screen are in `back/app/locales/<lang>.json`, by key.

## The public site in code

- **Server component**: `const { t, rich, tx } = await siteText()` from `@/lib/i18n/server`. `t("Text")`,
  `t("Up to {count} posts", { count })`, `rich("Read <a>the guide</a>", { a: (c) => <Link href="/x">{c}</Link> })`,
  `tx(CONTENT)` for a whole content object: every string in it that the dictionary knows comes back translated.
- **Client component** (`"use client"`): `const { t, rich, tx } = useSiteText()` from `@/components/i18n/useSiteText`.
  Its lines go to a client area (`put <area>:client`). Text a server parent passes as a prop is translated there already:
  do not wrap it twice.
- The first argument of `t`/`rich` is always a plain string in the source, never a variable or a template: `t(title)`
  cannot be found by the script. A string held in a content object goes through `tx`. A sentence built with a value
  (`` `From ${price} a month` ``) becomes `t("From {price} a month", { price })`.
- Never translate half a sentence, and never join translated pieces: word order differs. Use `rich` for a link or an
  accent inside a sentence.
- Links: `Link` from `@/components/i18n/SiteLink`; a plain `<a href="/pricing">` needs `href(…)` from the same object.
- A page's `<head>`: `export const generateMetadata = pageMetadata({ … })`. JSON-LD: give `<JsonLd>` the English data.
  Both find their lines in the dictionary, so a title is one whole string, and a title with a value in it is made with
  `t("… {value} …", { value })` first.
- Stays English: the blog's tags, the API docs, the legal texts, admin, names of networks, models and
  products, code, prompts sent to a model by the code, server error details.

A blog article is not in these stores: its translations are `blog/<slug>/i18n/<lang>.md` and `.json`, only for the
languages people search for it in.

## How it must read

Like a native copywriter wrote it for that market, not like a translation. Keep the meaning and every fact, number and
limit; change word order, idiom and sentence length freely. Short: a button, tab or label must fit where the English
fits (German: prefer the short word). No added claims, no exclamation marks the English lacks. Keep `{placeholders}`,
`<tags>`, ICU plurals (`one`/`other`), emoji, `\n`, non-breaking spaces (` `), and the product's own casing.
An ICU apostrophe before `{` or `<` is doubled (`''`).
A sentence a person copies (a prompt for their AI) keeps a space on both sides of an address, in Japanese, Korean and
Chinese too: without it the app it is pasted into opens the address with the next words stuck to it.

- **es**: international, neutral (Spain and Latin America both read it): *tú*, no *vosotros*, no *vos*; sentence
  case in titles; `¿…?` `¡…!`; "correo", "enlace", "subir", "eliminar"; numbers with a value stay as in English.
- **de**: *du*, lower case; sentence case, compounds with hyphens where long (*Social-Media-Beitrag*); „…“ quotes;
  no gender stars, use neutral words (*Team*, *Creator*).
- fr: *vous*; « » with narrow no-break spaces, no-break space before : ; ? !; plural one/other.
- pt: Brazilian, *você*; plural one/other.
- it: *tu*; plural one/other.
- nl: *je*; plural one/other.
- pl: *Ty* in verb forms, not capitalised, gender-neutral wording (no „zrobiłeś”); „ ”; plural one/few/many/other.
- cs: *vy* (vykání, lower case), gender-neutral; „ “; plural one/few/many/other.
- uk: the plural polite *you*, lower case; «»; living Ukrainian, no Russian calques; the fixed words are in
  `glossary/uk.md`; plural one/few/many/other.
- ru: the plural polite *you*, lower case; «»; the fixed words are in `glossary/ru.md`; plural one/few/many/other.
- tr: *siz*, polite-neutral; plural one/other (the noun stays singular after a number).
- vi: *bạn*; plural other only.
- id: *Anda* sparingly; plural other only.
- th: polite-neutral, no ครับ/ค่ะ; no spaces between words, a space between phrases; plural other only.
- ja: です・ます for sentences, noun or dictionary form for buttons; no あなた; 「」、。; half-width digits and Latin; plural other only.
- ko: 해요체 for sentences, noun or ~하기 for buttons; plural other only.
- zh: Simplified, 你; full-width ，。：？“”; a space between Chinese and Latin words or digits; plural other only.
- ar: Modern Standard Arabic; a verbal noun for buttons (جدولة، حفظ), masculine singular only where a sentence needs an address;
  ، ؟ ؛ and Western digits 0–9; plural zero/one/two/few/many/other. Write no direction marks: the layout handles direction.
- he: the infinitive or a noun for buttons (לשמור / שמירה: choose one and keep to it), plural address in sentences, gender-neutral;
  plural one/two/other.

A line of the app (ICU) has every plural form its language has, always with `other` (`check` finds a missing one). A line
of the site gets any number too, so word it to fit every number ("Days: {n}") or give its forms the same way:
`…` (no nesting, `#` is the number;
`lib/i18n/siteText.ts`). A phrase put into another line's `{credits}` keeps one case, so that line asks for no other
("…", not "…").

The example text of a font tool (`sample` in a page's `content.ts`) stays English in a language with no Latin letters:
Unicode has those styles for Latin letters only.

### Search

Page titles, H1s, meta descriptions and tool names must use the words people in that language type into Google, not a
literal translation ("social media scheduler": *programador de redes sociales* / *Social-Media-Planer*; "font
generator": *generador de letras* / *Schriftgenerator*; "caption": *textos* or *captions* / *Captions*, *Bildunterschriften*).
`<title>` up to 60 characters, meta description up to 155 (Chinese, Japanese, Korean: 30 and 78). The brand stays at the
end (`| Postory`). `locales/glossary/<lang>.md` has both for each language (Spanish and German share `es-de.md`): the term
that leads each page, with what people type a month (Google Ads, 2026-12), and the words the product uses. Keep to them.

## Right to left

Arabic and Hebrew turn the whole layout. Styles are written as ever (`ml-2`, `left-0`): `scripts/css-logical.mjs` turns left
and right into start and end at build. By hand, only what CSS cannot turn: a slide or a translate (`rtl:` variant), a
direction-bound drawing kept as it is (`dir="ltr"` on a chart, a logo, a phone mockup), an arrow icon (the "Languages"
block of `globals.css` flips the known ones), and JavaScript that reads `scrollLeft` or pointer x (`lib/direction.ts`).

## A new language

1. `lib/i18n/config.ts`: its code in `LOCALES`, name, Open Graph code, and `RTL_LOCALES` where it applies; its flag in
   `components/i18n/LocaleFlag.tsx`; its code in `back/app/locales/__init__.py` (then `back/openapi.json`,
   `npm run types:api`) and, where it differs, in the emoji picker and `lib/useDayPickerLocale.ts` (TypeScript asks).
2. An empty `{}` for each file another language has (`locales/<lang>.json`, `cloud/locales/site/<lang>/*.json`); the glossary;
   then `todo`, `put`, `back/app/locales/<lang>.json`, `public`, `check`.
3. Letters Inter and Manrope lack: a font file and its face in `app/fonts/fonts.css`, or the system font (as Arabic, Hebrew,
   Thai, Chinese, Japanese and Korean use).
