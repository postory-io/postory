/**
 * The address a sign-up most likely meant when its mail domain is a known
 * mistype ("name@gmil.com"), else null. A fixed list, never a guess by
 * distance: a real provider must not be "corrected". A hint only — the form
 * still takes what was typed.
 */
const DOMAIN_TYPOS: Record<string, string[]> = {
  "gmail.com": [
    "gmil.com",
    "gmal.com",
    "gmai.com",
    "gmial.com",
    "gamil.com",
    "gmaill.com",
    "gnail.com",
    "gmail.co",
    "gmail.cm",
    "gmail.con",
    "gmail.comm",
  ],
  "hotmail.com": ["hotmial.com", "hotmal.com", "hotmai.com", "hotmail.con"],
  "outlook.com": ["outlok.com", "outllok.com", "outlook.con"],
  "yahoo.com": ["yaho.com", "yahooo.com", "yahoo.con"],
  "icloud.com": ["iclod.com", "icoud.com", "icloud.con"],
};

export function suggestEmail(email: string): string | null {
  const at = email.lastIndexOf("@");
  if (at < 1) return null;
  const domain = email.slice(at + 1).trim().toLowerCase();
  const meant = Object.keys(DOMAIN_TYPOS).find((right) => DOMAIN_TYPOS[right].includes(domain));
  return meant ? `${email.slice(0, at)}@${meant}` : null;
}
