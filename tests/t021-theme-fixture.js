const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
  path.join(__dirname, "..", "static", "theme.js"),
  "utf8",
);

class FakeCustomEvent {
  constructor(type, options = {}) {
    this.type = type;
    this.detail = options.detail;
  }
}

function createRuntime({
  saved = null,
  systemLight = false,
  matchMedia = true,
  writeFailure = false,
} = {}) {
  const storage = new Map();
  if (saved !== null) storage.set("kiyora_theme", saved);
  const listeners = new Map();
  const systemListeners = [];
  const html = { dataset: {} };
  const colorScheme = { content: "dark" };
  const media = {
    matches: systemLight,
    addEventListener(name, listener) {
      if (name === "change") systemListeners.push(listener);
    },
  };
  const window = {
    localStorage: {
      getItem(key) {
        return storage.has(key) ? storage.get(key) : null;
      },
      setItem(key, value) {
        if (writeFailure) throw new Error("quota exceeded");
        storage.set(key, value);
      },
    },
    matchMedia: matchMedia ? () => media : undefined,
    addEventListener(name, listener) {
      listeners.set(name, listener);
    },
    dispatchEvent(event) {
      listeners.get(event.type)?.(event);
      return true;
    },
  };
  const document = {
    documentElement: html,
    querySelector(selector) {
      return selector === 'meta[name="color-scheme"]' ? colorScheme : null;
    },
    createEvent() {
      return { initEvent(type) { this.type = type; } };
    },
  };
  vm.runInNewContext(source, {
    window,
    document,
    CustomEvent: FakeCustomEvent,
  });
  return {
    window,
    html,
    colorScheme,
    media,
    storage,
    systemChange(light) {
      media.matches = light;
      for (const listener of systemListeners) listener();
    },
    storageChange(key, value) {
      if (value === null) storage.delete(key);
      else storage.set(key, value);
      listeners.get("storage")?.({ key, newValue: value });
    },
  };
}

{
  const runtime = createRuntime();
  if (runtime.window.KiyoraTheme.preference !== "system") {
    throw new Error("missing preference did not default to System");
  }
  if (runtime.window.KiyoraTheme.resolved !== "dark") {
    throw new Error("missing System preference did not paint Tide");
  }
  if (runtime.html.dataset.theme !== "dark" || runtime.colorScheme.content !== "dark") {
    throw new Error("initial Tide attributes were not applied");
  }
}

{
  const runtime = createRuntime({ saved: "invalid", systemLight: true });
  if (runtime.window.KiyoraTheme.preference !== "system" ||
      runtime.window.KiyoraTheme.resolved !== "light") {
    throw new Error("invalid preference did not fall back to System/Mist");
  }
}

{
  const runtime = createRuntime({ saved: "system", systemLight: false, matchMedia: false });
  if (runtime.window.KiyoraTheme.resolved !== "dark") {
    throw new Error("unavailable system detection did not fall back to Tide");
  }
}

{
  const runtime = createRuntime({ saved: "system", systemLight: false });
  const result = runtime.window.KiyoraTheme.setPreference("light");
  if (!result.persisted || result.resolved !== "light") {
    throw new Error("successful persistence result was not reported");
  }
  if (runtime.storage.get("kiyora_theme") !== "light") {
    throw new Error("manual preference was not persisted");
  }
  runtime.systemChange(false);
  if (runtime.html.dataset.theme !== "light") {
    throw new Error("manual preference did not override system changes");
  }
  runtime.window.KiyoraTheme.setPreference("system");
  runtime.systemChange(true);
  if (runtime.html.dataset.theme !== "light" || runtime.colorScheme.content !== "light") {
    throw new Error("System did not follow a live light change");
  }
  runtime.systemChange(false);
  if (runtime.html.dataset.theme !== "dark") {
    throw new Error("System did not follow a live dark change");
  }
  runtime.storageChange("kiyora_theme", "light");
  if (runtime.window.KiyoraTheme.preference !== "light") {
    throw new Error("shared preference did not update from storage");
  }
}

{
  const runtime = createRuntime({ saved: "dark", writeFailure: true });
  const result = runtime.window.KiyoraTheme.setPreference("light");
  if (result.persisted !== false || result.resolved !== "light") {
    throw new Error("failed persistence result was not reported");
  }
  if (runtime.window.KiyoraTheme.preference !== "light" ||
      runtime.html.dataset.theme !== "light") {
    throw new Error("failed persistence did not preserve the current-page override");
  }
  if (runtime.storage.get("kiyora_theme") !== "dark") {
    throw new Error("failed persistence unexpectedly changed the saved preference");
  }
}

{
  const sourceRuntime = createRuntime({ saved: "dark" });
  Object.defineProperty(sourceRuntime.window.localStorage, "getItem", {
    value() { throw new Error("blocked"); },
  });
  if (sourceRuntime.window.KiyoraTheme.refresh() !== "dark") {
    throw new Error("storage refresh unexpectedly replaced the Tide fallback");
  }
}

{
  const appSource = fs.readFileSync(
    path.join(__dirname, "..", "static", "app.js"),
    "utf8",
  );
  const start = appSource.indexOf("function setThemePreference");
  const end = appSource.indexOf("\nfunction toggleTheme", start);
  if (start < 0 || end < 0) throw new Error("theme preference handler not found");
  const notices = [];
  const handler = new Function(
    "window",
    "document",
    "toast",
    `${appSource.slice(start, end)}; return setThemePreference;`,
  )(
    {
      setTimeout() {},
      KiyoraTheme: {
        setPreference() {
          return { preference: "light", resolved: "light", persisted: false };
        },
      },
    },
    { documentElement: { classList: { add() {}, remove() {} } } },
    (message, type) => notices.push({ message, type }),
  );
  handler("light");
  if (notices.length !== 1 || notices[0].type !== "warn" ||
      !notices[0].message.includes("page only") ||
      !notices[0].message.includes("could not save")) {
    throw new Error("failed persistence did not produce an explicit warning");
  }
}

console.log("theme preference and system-change fixture: PASS");
