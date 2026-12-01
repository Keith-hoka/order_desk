/**
 * Message catalogues for the review UI: English, 简体中文, 繁體中文.
 *
 * The locale lives in a cookie (no URL change), read on the server for server
 * components and handed to client components through LocaleProvider. Only the
 * interface is translated: an email, a document and anything a customer wrote
 * are always shown exactly as they arrived.
 */
import en from "@/messages/en.json";
import zhHans from "@/messages/zh-Hans.json";
import zhHant from "@/messages/zh-Hant.json";

export const LOCALES = ["en", "zh-Hans", "zh-Hant"] as const;
export type Locale = (typeof LOCALES)[number];
export const LOCALE_NAMES: Record<Locale, string> = {
  en: "English",
  "zh-Hans": "简体中文",
  "zh-Hant": "繁體中文",
};
export const LOCALE_COOKIE = "locale";

export type MessageKey = keyof typeof en;
const CATALOGUES: Record<Locale, Record<string, string>> = {
  en,
  "zh-Hans": zhHans,
  "zh-Hant": zhHant,
};

export type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

export function isLocale(value: string | undefined): value is Locale {
  return LOCALES.includes(value as Locale);
}

/** The message in the locale, with {name} placeholders filled in. */
export function translator(locale: Locale): Translate {
  const messages = CATALOGUES[locale];
  return (key, params = {}) =>
    (messages[key] ?? en[key]).replace(/\{(\w+)\}/g, (_, name) => String(params[name] ?? ""));
}
