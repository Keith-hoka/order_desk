import "server-only";
import { cookies } from "next/headers";
import { LOCALE_COOKIE, isLocale, translator, type Locale, type Translate } from "./i18n";

/** The locale the person chose (a cookie), English until they choose. */
export async function getLocale(): Promise<Locale> {
  const value = (await cookies()).get(LOCALE_COOKIE)?.value;
  return isLocale(value) ? value : "en";
}

export async function getT(): Promise<Translate> {
  return translator(await getLocale());
}
