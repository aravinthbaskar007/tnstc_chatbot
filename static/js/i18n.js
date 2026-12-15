/**
 * Client-side i18n controller for TNSTC AI.
 * Loads static/i18n/<lang>.json, translates all data-i18n elements without reload,
 * and persists language selection in localStorage.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "tnstc_ai_lang";
  const API_BASE = (document.body && document.body.dataset.apiBase) || "";
  const cache = {};
  let currentLang = (document.body && document.body.dataset.defaultLang) || "en";

  function resolveKey(bundle, key) {
    if (!bundle || !key) return key;
    const parts = key.split(".");
    let node = bundle;
    for (const part of parts) {
      if (node && typeof node === "object" && Object.prototype.hasOwnProperty.call(node, part)) {
        node = node[part];
      } else {
        return key;
      }
    }
    return node;
  }

  async function loadBundle(lang) {
    if (cache[lang]) {
      return cache[lang];
    }
    const response = await fetch(`${API_BASE}/static/i18n/${encodeURIComponent(lang)}.json`, {
      cache: "no-cache",
    });
    if (!response.ok) {
      throw new Error(`Failed to load i18n bundle: ${lang}`);
    }
    const data = await response.json();
    cache[lang] = data;
    return data;
  }

  function applyBundleToDom(bundle, lang) {
    document.documentElement.lang = lang;

    const titleVal = resolveKey(bundle, "meta.title");
    if (typeof titleVal === "string" && titleVal !== "meta.title") {
      document.title = titleVal;
    }

    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      const val = resolveKey(bundle, key);
      if (typeof val === "string") {
        el.textContent = val;
      }
    });

    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const key = el.getAttribute("data-i18n-placeholder");
      const val = resolveKey(bundle, key);
      if (typeof val === "string") {
        el.setAttribute("placeholder", val);
      }
    });

    document.querySelectorAll("[data-i18n-aria]").forEach((el) => {
      const key = el.getAttribute("data-i18n-aria");
      const val = resolveKey(bundle, key);
      if (typeof val === "string") {
        el.setAttribute("aria-label", val);
      }
    });

    document.querySelectorAll(".lang-btn[data-lang]").forEach((btn) => {
      const active = btn.getAttribute("data-lang") === lang;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  async function setLanguage(lang) {
    const target = lang === "ta" ? "ta" : "en";
    try {
      const bundle = await loadBundle(target);
      currentLang = target;
      try {
        localStorage.setItem(STORAGE_KEY, target);
      } catch (_err) {
        // Ignore storage errors in restricted environments
      }
      applyBundleToDom(bundle, target);
      window.dispatchEvent(
        new CustomEvent("tnstc:languagechange", { detail: { lang: target, bundle } })
      );
    } catch (err) {
      console.error("i18n switch error:", err);
    }
  }

  function getLanguage() {
    return currentLang;
  }

  function t(key) {
    const bundle = cache[currentLang];
    const val = resolveKey(bundle, key);
    return val;
  }

  async function initI18n() {
    let saved = null;
    try {
      saved = localStorage.getItem(STORAGE_KEY);
    } catch (_err) {
      saved = null;
    }
    const initial = saved === "ta" || saved === "en" ? saved : currentLang;
    await setLanguage(initial);

    document.querySelectorAll(".lang-btn[data-lang]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = btn.getAttribute("data-lang");
        if (chosen && chosen !== currentLang) {
          setLanguage(chosen);
        }
      });
    });
  }

  window.TNSTC_I18N = {
    API_BASE,
    init: initI18n,
    setLanguage,
    getLanguage,
    t,
  };

  document.addEventListener("DOMContentLoaded", () => {
    initI18n();
  });
})();
