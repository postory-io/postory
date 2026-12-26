/** Public pages that exist in every language, as first path segments: this edition has no public site. */
export const TRANSLATED_ROOTS: readonly string[] = [];

/** Public pages whose single articles may have some other languages: none here. */
export const ARTICLE_ROOTS: readonly string[] = [];

/** Public pages kept in English, whatever language the reader uses. */
export const ENGLISH_ROOTS: readonly string[] = ["docs"];

/** No public site stands before the sign-in page: no home to go back to, no closed sign-up to announce. */
export const PUBLIC_SITE: boolean = false;
