const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "studio.js"), "utf8");

class ClassList {
  constructor(...names) { this.names = new Set(names); }
  add(...names) { names.forEach((name) => this.names.add(name)); }
  remove(...names) { names.forEach((name) => this.names.delete(name)); }
  contains(name) { return this.names.has(name); }
  toggle(name, active) {
    if (active) this.names.add(name);
    else this.names.delete(name);
  }
}

let documentObject = { activeElement: null };
const allFocusables = [];

function element(id, names = []) {
  return {
    id,
    dataset: {},
    classList: new ClassList(...names),
    attrs: {},
    inert: false,
    hidden: false,
    isConnected: true,
    parentElement: null,
    children: [],
    focused: false,
    setAttribute(name, value) { this.attrs[name] = value; },
    getAttribute(name) { return this.attrs[name] ?? null; },
    removeAttribute(name) { delete this.attrs[name]; },
    contains(target) { return target === this || this.children.some((child) => child.contains(target)); },
    closest(selector) {
      if (selector.includes(".hidden") && this.classList.contains("hidden")) return this;
      if (selector.includes("[hidden]") && this.hidden) return this;
      if (selector.startsWith(".") && this.classList.contains(selector.slice(1))) return this;
      return this.parentElement ? this.parentElement.closest(selector) : null;
    },
    matches(selector) { return selector.startsWith(".") && this.classList.contains(selector.slice(1)); },
    querySelectorAll() { return this.children; },
    getClientRects() { return this.hidden || this.classList.contains("hidden") ? [] : [{}]; },
    focus() {
      for (const candidate of allFocusables) candidate.focused = false;
      this.focused = true;
      documentObject.activeElement = this;
    },
  };
}

function extract(startText, endText, name, args = []) {
  const start = source.indexOf(startText);
  const end = source.indexOf(endText, start);
  return new Function(...args, `${source.slice(start, end)}; return ${name};`);
}

const stateStart = source.indexOf("function studioItemState");
const stateEnd = source.indexOf("\nfunction studioSelectedItem", stateStart);
const studioItemState = new Function(
  `${source.slice(stateStart, stateEnd)}; return studioItemState;`,
)();
const queued = studioItemState({
  jobs: [{ id: "queued-1", status: "queued" }],
  active_job_id: "queued-1",
});
if (queued.tone !== "queued" || queued.label !== "Queued") {
  throw new Error("queued active_job_id was misclassified as generating");
}
const acceptedQueued = studioItemState({
  chosen_job_id: "accepted-1",
  active_job_id: "queued-1",
  jobs: [
    { id: "accepted-1", status: "succeeded" },
    { id: "queued-1", status: "queued" },
  ],
});
if (acceptedQueued.tone !== "queued" || !acceptedQueued.label.includes("Accepted")) {
  throw new Error("accepted + queued scene lost acceptance or active work");
}
const acceptedRunning = studioItemState({
  chosen_job_id: "accepted-1",
  active_job_id: "running-1",
  jobs: [
    { id: "accepted-1", status: "succeeded" },
    { id: "running-1", status: "running" },
  ],
});
if (acceptedRunning.tone !== "running" || !acceptedRunning.label.includes("Accepted")) {
  throw new Error("accepted + running scene lost acceptance or active work");
}
if (studioItemState({ jobs: [{ status: "failed" }, { status: "succeeded" }] }).tone !== "ready") {
  throw new Error("available succeeded take should remain ready");
}

const navigationList = element("studio-project-list");
const oldScene = element("old-scene");
oldScene.dataset.studioItemId = "scene-1";
oldScene.parentElement = navigationList;
navigationList.children = [oldScene];
allFocusables.push(oldScene);
oldScene.focus();
const focusKeyStart = source.indexOf("function studioNavigationFocusKey");
const focusKeyEnd = source.indexOf("\nfunction renderStudioProjects", focusKeyStart);
const navigationFocus = new Function(
  "document",
  `${source.slice(focusKeyStart, focusKeyEnd)}
   return { studioNavigationFocusKey, restoreStudioNavigationFocus };`,
)(documentObject);
const key = navigationFocus.studioNavigationFocusKey(navigationList);
if (key.itemId !== "scene-1") throw new Error("scene activation focus key was not captured");
const newScene = element("new-scene");
newScene.dataset.studioItemId = "scene-1";
newScene.parentElement = navigationList;
navigationList.children = [newScene];
allFocusables.push(newScene);
navigationFocus.restoreStudioNavigationFocus(navigationList, key);
if (documentObject.activeElement !== newScene) {
  throw new Error("refresh did not restore focus to the replacement scene button");
}

const STUDIO = {
  project: { id: "image-empty", kind: "image", items: [] },
  selectedItemId: null,
  sheetOpen: false,
  sheetReturnFocus: null,
  sheetReturnSelector: null,
  sheetInertElements: [],
  nestedDialog: null,
  nestedReturnFocus: null,
};
let narrow = true;
const windowObject = { matchMedia: () => ({ matches: narrow }) };

const inspector = element("studio-inspector", ["studio-inspector"]);
inspector.setAttribute("aria-hidden", "true");
const scrim = element("studio-inspector-scrim", ["hidden"]);
const close = element("studio-inspector-close");
const draftSummary = element("studio-draft-summary");
draftSummary.parentElement = inspector;
const draftPrompt = element("studio-draft-prompt");
const generate = element("studio-generate");
inspector.children = [close, draftSummary, draftPrompt, generate];
for (const child of inspector.children) child.parentElement = inspector;
const topbar = element("topbar");
const studioBar = element("studio-view-bar");
const rail = element("studio-rail", ["studio-rail"]);
const main = element("studio-main", ["studio-main"]);
const launcher = element("studio-inspector-open");
const boardScene = element("board-scene", ["studio-card"]);
boardScene.dataset.studioItemId = "scene-1";
allFocusables.push(close, draftSummary, draftPrompt, generate, launcher, boardScene);

const castDialog = element("studio-cast-modal", ["hidden"]);
const castTrigger = element("cast-trigger");
const castName = element("studio-cast-name");
castDialog.children = [castName];
castName.parentElement = castDialog;
allFocusables.push(castTrigger, castName);
const compareDialog = element("compare-modal", ["hidden"]);
const compareTrigger = element("compare-trigger");
const compareClose = element("btn-close-compare");
compareDialog.children = [compareClose];
compareClose.parentElement = compareDialog;
allFocusables.push(compareTrigger, compareClose);
const stoppedDialog = element("kiyora-stopped", ["hidden"]);

const nodes = {
  "#studio-inspector": inspector,
  "#studio-inspector-scrim": scrim,
  "#studio-view-bar": studioBar,
  "#studio-inspector-close": close,
  "#studio-draft:not(.hidden) summary": draftSummary,
  "#studio-item-label": null,
  "#studio-cast:not(.hidden) summary": null,
  "#studio-cast-modal": castDialog,
  "#compare-modal": compareDialog,
  "#kiyora-stopped": stoppedDialog,
};
documentObject = {
  body: element("body"),
  activeElement: launcher,
  querySelector(selector) {
    if (selector === ".topbar") return topbar;
    if (selector === ".studio-rail") return rail;
    if (selector === ".studio-main") return main;
    return null;
  },
  querySelectorAll(selector) {
    if (selector === "[data-studio-item-id]") return [boardScene];
    return [];
  },
};
const query = (selector) => {
  if (selector === ".studio-rail") return rail;
  if (selector === ".studio-main") return main;
  return nodes[selector] || null;
};
const requestAnimationFrame = (callback) => callback();
const sheetStart = source.indexOf("function studioSheetLayout");
const sheetEnd = source.indexOf("\nfunction renderStudio", sheetStart);
const sheetFunctions = new Function(
  "STUDIO", "window", "$", "document", "requestAnimationFrame", "studioSelectedItem",
  "closeStudioCastModal", "closeCompare",
  `${source.slice(sheetStart, sheetEnd)}
   return {
     syncStudioInspectorSheet,
     openStudioInspectorSheet,
     openStudioInspector,
     closeStudioInspectorSheet,
     suspendStudioForStopped,
     handleStudioSheetKeyboard,
     openStudioNestedDialog,
     closeStudioNestedDialog,
     handleStudioNestedDialogKeyboard,
   };`,
)(
  STUDIO,
  windowObject,
  query,
  documentObject,
  requestAnimationFrame,
  () => STUDIO.project.items[0] || null,
  () => {
    castDialog.classList.add("hidden");
    sheetFunctions.closeStudioNestedDialog(castDialog);
  },
  () => {
    compareDialog.classList.add("hidden");
    sheetFunctions.closeStudioNestedDialog(compareDialog);
  },
);

for (const kind of ["image", "video"]) {
  STUDIO.project = { id: `${kind}-empty`, kind, items: [] };
  STUDIO.selectedItemId = null;
  STUDIO.sheetOpen = false;
  launcher.focus();
  sheetFunctions.openStudioInspector();
  if (!STUDIO.sheetOpen || documentObject.activeElement !== draftSummary) {
    throw new Error(`${kind} empty project did not open Draft from project launcher`);
  }
  sheetFunctions.closeStudioInspectorSheet();
  if (documentObject.activeElement !== launcher) {
    throw new Error(`${kind} empty project did not restore the launcher`);
  }
}

STUDIO.project.items = [{ id: "scene-1" }];
STUDIO.selectedItemId = null;
launcher.focus();
const selectStart = source.indexOf("function selectStudioItem");
const selectEnd = source.indexOf("\nasync function openStudioView", selectStart);
const selectStudioItem = new Function(
  "STUDIO", "document", "updateUrl", "renderStudio", "openStudioInspectorSheet",
  `${source.slice(selectStart, selectEnd)}; return selectStudioItem;`,
)(
  STUDIO,
  documentObject,
  () => {},
  () => {},
  (options) => sheetFunctions.openStudioInspectorSheet(options),
);
selectStudioItem("scene-1", { openSheet: true, returnFocus: boardScene });
if (STUDIO.selectedItemId !== "scene-1") throw new Error("scene activation did not select item");
if (STUDIO.sheetReturnFocus !== boardScene) {
  throw new Error("scene launcher was not captured from the activation target");
}
if (!STUDIO.sheetOpen || inspector.inert || scrim.classList.contains("hidden")) {
  throw new Error("mobile sheet did not open");
}
if (!topbar.inert || !studioBar.inert || !rail.inert || !main.inert) {
  throw new Error("sheet did not inert covered Studio content");
}
generate.focus();
let trapped = false;
sheetFunctions.handleStudioSheetKeyboard({
  key: "Tab",
  shiftKey: false,
  preventDefault() { trapped = true; },
});
if (!trapped || documentObject.activeElement !== close) throw new Error("Tab did not wrap in sheet");
close.focus();
sheetFunctions.handleStudioSheetKeyboard({
  key: "Tab",
  shiftKey: true,
  preventDefault() {},
});
if (documentObject.activeElement !== generate) throw new Error("Shift+Tab did not wrap in sheet");

castTrigger.focus();
castDialog.classList.remove("hidden");
sheetFunctions.openStudioNestedDialog(castDialog);
castName.focus();
if (!inspector.inert || castDialog.classList.contains("studio-nested-dialog") === false) {
  throw new Error("Cast did not suspend sheet ownership");
}
let stopped = false;
sheetFunctions.handleStudioNestedDialogKeyboard({
  key: "Escape",
  preventDefault() {},
  stopImmediatePropagation() { stopped = true; },
});
if (!stopped || inspector.inert || STUDIO.nestedDialog !== null) {
  throw new Error("Cast Escape did not close only the front dialog");
}
if (documentObject.activeElement !== castTrigger) {
  throw new Error("Cast did not restore focus to its sheet trigger");
}

compareTrigger.focus();
compareDialog.classList.remove("hidden");
sheetFunctions.openStudioNestedDialog(compareDialog);
compareClose.focus();
sheetFunctions.handleStudioNestedDialogKeyboard({
  key: "Escape",
  preventDefault() {},
  stopImmediatePropagation() {},
});
if (inspector.inert || STUDIO.nestedDialog !== null) {
  throw new Error("Compare Escape did not restore the sheet");
}
if (documentObject.activeElement !== compareTrigger) {
  throw new Error("Compare did not restore focus to its sheet trigger");
}

sheetFunctions.handleStudioSheetKeyboard({
  key: "Escape",
  shiftKey: false,
  preventDefault() {},
});
if (STUDIO.sheetOpen || !inspector.inert || topbar.inert || rail.inert || main.inert) {
  throw new Error("sheet Escape did not release the mobile modal");
}
if (documentObject.activeElement !== boardScene) {
  throw new Error("sheet did not restore scene focus");
}

sheetFunctions.openStudioInspectorSheet({ returnFocus: boardScene });
compareTrigger.focus();
compareDialog.classList.remove("hidden");
sheetFunctions.openStudioNestedDialog(compareDialog);
compareClose.focus();
stoppedDialog.classList.remove("hidden");
const focusBeforeTakeover = documentObject.activeElement;
sheetFunctions.suspendStudioForStopped();
if (
  STUDIO.sheetOpen
  || STUDIO.nestedDialog
  || !compareDialog.classList.contains("hidden")
  || compareDialog.classList.contains("studio-nested-dialog")
) {
  throw new Error("stopped takeover did not suspend sheet and nested Compare");
}
if (topbar.inert || studioBar.inert || rail.inert || main.inert) {
  throw new Error("Studio inert set was not released for stopped takeover");
}
if (documentObject.activeElement !== focusBeforeTakeover) {
  throw new Error("Studio cleanup restored focus behind the stopped alert");
}
let takeoverPrevented = false;
sheetFunctions.handleStudioSheetKeyboard({
  key: "Tab",
  preventDefault() { takeoverPrevented = true; },
});
sheetFunctions.handleStudioNestedDialogKeyboard({
  key: "Escape",
  preventDefault() { takeoverPrevented = true; },
  stopImmediatePropagation() { takeoverPrevented = true; },
});
if (takeoverPrevented) throw new Error("Studio handlers intercepted stopped takeover input");

narrow = false;
sheetFunctions.syncStudioInspectorSheet();
if (inspector.inert || inspector.getAttribute("aria-hidden") !== "false") {
  throw new Error("desktop inspector did not return to normal region behavior");
}
console.log("Studio activation, refresh, sheet and nested-dialog fixture: PASS");
