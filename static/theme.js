/* Shared browser theme preference. Runs synchronously before the stylesheets. */
(() => {
  const STORAGE_KEY = "kiyora_theme";
  const VALID_PREFERENCES = new Set(["system", "dark", "light"]);
  let preference = "system";
  let resolved = "dark";
  let mediaQuery = null;

  function normalize(value) {
    return VALID_PREFERENCES.has(value) ? value : "system";
  }

  function readPreference() {
    try {
      return normalize(window.localStorage.getItem(STORAGE_KEY));
    } catch {
      return "system";
    }
  }

  function resolveTheme(value) {
    if (value !== "system") return value;
    return mediaQuery && mediaQuery.matches ? "light" : "dark";
  }

  function emitChange(persisted) {
    if (typeof window.CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("kiyora:themechange", {
        detail: { preference, resolved, persisted },
      }));
      return;
    }
    const event = document.createEvent("Event");
    event.initEvent("kiyora:themechange", false, false);
    window.dispatchEvent(event);
  }

  function apply(value, { persist = false, emit = true } = {}) {
    preference = normalize(value);
    resolved = resolveTheme(preference);
    let persisted = null;
    if (persist) {
      try {
        window.localStorage.setItem(STORAGE_KEY, preference);
        persisted = true;
      } catch {
        /* The current page can still apply a non-persistent browser override. */
        persisted = false;
      }
    }
    document.documentElement.dataset.theme = resolved;
    const colorScheme = document.querySelector('meta[name="color-scheme"]');
    if (colorScheme) colorScheme.content = resolved;
    if (emit) emitChange(persisted);
    return { preference, resolved, persisted };
  }

  try {
    if (typeof window.matchMedia === "function") {
      mediaQuery = window.matchMedia("(prefers-color-scheme: light)");
    }
  } catch {
    mediaQuery = null;
  }

  const onSystemChange = () => {
    if (preference === "system" && resolveTheme("system") !== resolved) {
      apply("system");
    }
  };
  if (mediaQuery) {
    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", onSystemChange);
    } else if (typeof mediaQuery.addListener === "function") {
      mediaQuery.addListener(onSystemChange);
    }
  }

  window.addEventListener("storage", (event) => {
    if (event.key === STORAGE_KEY) apply(readPreference());
  });
  window.addEventListener("focus", onSystemChange);
  if (typeof window.setInterval === "function") {
    window.setInterval(onSystemChange, 1000);
  }

  window.KiyoraTheme = Object.freeze({
    storageKey: STORAGE_KEY,
    get preference() {
      return preference;
    },
    get resolved() {
      return resolved;
    },
    setPreference(value) {
      return apply(value, { persist: true });
    },
    refresh() {
      return apply(readPreference()).resolved;
    },
  });

  apply(readPreference(), { emit: false });
})();
