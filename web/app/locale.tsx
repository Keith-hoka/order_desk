"use client";

import { createContext, useContext, useTransition } from "react";
import { useRouter } from "next/navigation";
import { LOCALES, LOCALE_NAMES, translator, type Locale, type Translate } from "@/lib/i18n";
import { setLocaleAction } from "./locale-actions";

const LocaleContext = createContext<Locale>("en");

export function LocaleProvider({ locale, children }: { locale: Locale; children: React.ReactNode }) {
  return <LocaleContext.Provider value={locale}>{children}</LocaleContext.Provider>;
}

/** The translate function for the person's chosen language. */
export function useT(): Translate {
  return translator(useContext(LocaleContext));
}

/** The language switcher: sets the cookie and re-renders the page. */
export function LocaleSwitcher() {
  const locale = useContext(LocaleContext);
  const [pending, startTransition] = useTransition();
  const router = useRouter();
  return (
    <select
      aria-label="Language"
      value={locale}
      disabled={pending}
      onChange={(e) =>
        startTransition(async () => {
          await setLocaleAction(e.target.value);
          router.refresh();
        })
      }
      className="rounded border border-line bg-surface px-1 py-0.5 text-xs text-ink-soft"
    >
      {LOCALES.map((l) => (
        <option key={l} value={l}>
          {LOCALE_NAMES[l]}
        </option>
      ))}
    </select>
  );
}
