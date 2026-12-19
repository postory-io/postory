import { ENGLISH_ROOTS, TRANSLATED_ROOTS } from "@/edition/publicRoots";

import { DEFAULT_LOCALE, LOCALE_COOKIE, LOCALES, OTHER_SCRIPT, PREFIXED_LOCALES } from "./config";

/** Where the page that sent the reader on keeps the referrer they came with. */
const REFERRER_KEY = "postory_locale_referrer";

/**
 * Settles the reader's language before anything is drawn. Runs inline in <head>, so it
 * is plain ES5 with no imports; localeBootScript.test.ts runs it.
 *
 *   1. A URL with a language (`/de/…`, a search result) wins and is remembered.
 *   2. Else the remembered language, else the browser's first one we have, else English;
 *      remembered too.
 *   3. A translated page at its plain English URL opens in that language. The real
 *      referrer travels along: the redirect would otherwise name us as the source of
 *      every such visit (first touch, product analytics).
 *   4. An app page rendered in another language (a first visit, before the cookie)
 *      reloads once, in the right one: only after the cookie reads back, and never twice
 *      for one address, so neither a browser that keeps no cookie nor the 404 (one English
 *      document) can loop.
 *
 * Crawlers keep no cookie and ask in English, so each URL stays the language it says.
 */
export const LOCALE_BOOT_SCRIPT = `(function(){try{
var d=document,l=location,C=${JSON.stringify(LOCALE_COOKIE)},K=${JSON.stringify(REFERRER_KEY)};
var all=${JSON.stringify(LOCALES)},prefixed=${JSON.stringify(PREFIXED_LOCALES)};
var translated=${JSON.stringify(TRANSLATED_ROOTS.length ? ["", ...TRANSLATED_ROOTS] : [])},english=${JSON.stringify(ENGLISH_ROOTS)};
try{var r=sessionStorage.getItem(K);if(r!==null){sessionStorage.removeItem(K);Object.defineProperty(d,"referrer",{configurable:true,get:function(){return r}})}}catch(e){}
function read(){var m=d.cookie.match(new RegExp("(?:^|; )"+C+"=([^;]*)"));return m&&all.indexOf(m[1])>=0?m[1]:null}
var root=l.pathname.split("/")[1]||"",named=prefixed.indexOf(root)>=0?root:null,saved=read(),want=named||saved;
if(!want){var langs=navigator.languages&&navigator.languages.length?navigator.languages:[navigator.language||""];
for(var i=0;i<langs.length&&!want;i++){var g=String(langs[i]).toLowerCase(),b=g.split("-")[0];if(all.indexOf(b)>=0&&!new RegExp(${JSON.stringify(OTHER_SCRIPT)}).test(g))want=b}}
want=want||${JSON.stringify(DEFAULT_LOCALE)};
if(want!==saved)d.cookie=C+"="+want+"; Path=/; Max-Age=31536000; SameSite=Lax"+(l.protocol==="https:"?"; Secure":"");
if(named||english.indexOf(root)>=0)return;
if(translated.indexOf(root)>=0){if(want!==${JSON.stringify(DEFAULT_LOCALE)}){try{sessionStorage.setItem(K,d.referrer)}catch(e){}l.replace("/"+want+(l.pathname==="/"?"":l.pathname)+l.search+l.hash)}return}
if(d.documentElement.lang!==want&&read()===want){var k=K+"_reload",at=want+l.pathname;if(sessionStorage.getItem(k)!==at){sessionStorage.setItem(k,at);l.reload()}}
}catch(e){}})();`;
