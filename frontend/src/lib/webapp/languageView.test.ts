import { describe, expect, it } from "vitest";

import { computeLanguageView } from "./languageView.js";

describe("computeLanguageView", () => {
  it("uses webapp defaults before configured and i18n-only languages", () => {
    const view = computeLanguageView({
      cfgLanguages: [{ code: "de", label: "Deutsch custom", flag: "DE" }],
      currentLang: "de",
      i18nMessages: { fr: {}, es: {} },
    });

    expect(view.languageCodes).toEqual(["ru", "en", "de", "fr", "es"]);
    expect(view.currentLanguageOption).toEqual({
      value: "de",
      label: "Deutsch custom",
      flag: "DE",
    });
  });

  it("falls back to built-in labels and flags", () => {
    const view = computeLanguageView({
      cfgLanguages: [],
      currentLang: "en",
      i18nMessages: {},
    });

    expect(view.languageOptions[1]).toEqual({
      value: "en",
      label: "English",
      flag: "\u{1F1EC}\u{1F1E7}",
    });
    expect(view.currentLanguageOption?.value).toBe("en");
  });

  it("adds the current language when it is not otherwise configured", () => {
    const view = computeLanguageView({
      cfgLanguages: [],
      currentLang: "it",
      i18nMessages: {},
    });

    expect(view.languageCodes).toEqual(["ru", "en", "it"]);
    expect(view.currentLanguageOption).toEqual({
      value: "it",
      label: "IT",
      flag: "\u{1F3F3}\uFE0F",
    });
  });

  it("provides built-in labels and flags for kk, ky, tg, and uz", () => {
    const view = computeLanguageView({
      cfgLanguages: [{ code: "kk" }, { code: "ky" }, { code: "tg" }, { code: "uz" }],
      currentLang: "uz",
      i18nMessages: {},
    });

    expect(view.languageCodes).toEqual(["ru", "en", "kk", "ky", "tg", "uz"]);
    expect(view.languageOptions.slice(2)).toEqual([
      { value: "kk", label: "Kazakh", flag: "\u{1F1F0}\u{1F1FF}" },
      { value: "ky", label: "Kyrgyz", flag: "\u{1F1F0}\u{1F1EC}" },
      { value: "tg", label: "Tajik", flag: "\u{1F1F9}\u{1F1EF}" },
      { value: "uz", label: "Oʻzbekcha", flag: "\u{1F1FA}\u{1F1FF}" },
    ]);
    expect(view.currentLanguageOption?.value).toBe("uz");
  });
});
