/* Studio area selection: a rectangular region drawn on an item's source image.
 * The region is stored as fractions of the image (x, y, w, h in 0..1) so it
 * survives resizing and different output resolutions. */
(() => {
  "use strict";

  const MIN = 0.02;
  const NUDGE = 0.01;
  const HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

  const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));
  const round = (value) => Math.round(value * 10000) / 10000;

  let dialog = null;
  let frame = null;
  let image = null;
  let box = null;
  let readout = null;
  let applyButton = null;
  let rect = null;
  let session = null;
  let drag = null;

  function describe(region, natural) {
    if (!region) return "Whole image";
    const percent = `${Math.round(region.w * 100)}% × ${Math.round(region.h * 100)}%`;
    if (!natural || !natural.width) return percent;
    const pixels = `${Math.round(region.w * natural.width)} × ${Math.round(region.h * natural.height)} px`;
    return `${percent} · ${pixels}`;
  }

  function place(element, region) {
    element.style.left = `${region.x * 100}%`;
    element.style.top = `${region.y * 100}%`;
    element.style.width = `${region.w * 100}%`;
    element.style.height = `${region.h * 100}%`;
  }

  function paint() {
    box.classList.toggle("hidden", !rect);
    if (rect) place(box, rect);
    readout.textContent = describe(rect, { width: image.naturalWidth, height: image.naturalHeight });
    applyButton.textContent = rect ? "Use this area" : "Use whole image";
    $("#btn-region-clear").disabled = !rect;
  }

  function point(event) {
    const bounds = image.getBoundingClientRect();
    return {
      x: clamp((event.clientX - bounds.left) / bounds.width, 0, 1),
      y: clamp((event.clientY - bounds.top) / bounds.height, 0, 1),
    };
  }

  function normalise(a, b) {
    const x = Math.min(a.x, b.x);
    const y = Math.min(a.y, b.y);
    return { x, y, w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
  }

  function resize(start, handle, now, origin) {
    let { x, y, w, h } = start;
    const right = x + w;
    const bottom = y + h;
    const dx = now.x - origin.x;
    const dy = now.y - origin.y;
    if (handle.includes("w")) {
      x = clamp(start.x + dx, 0, right - MIN);
      w = right - x;
    }
    if (handle.includes("e")) w = clamp(start.w + dx, MIN, 1 - start.x);
    if (handle.includes("n")) {
      y = clamp(start.y + dy, 0, bottom - MIN);
      h = bottom - y;
    }
    if (handle.includes("s")) h = clamp(start.h + dy, MIN, 1 - start.y);
    return { x, y, w, h };
  }

  function onDown(event) {
    if (event.button !== undefined && event.button !== 0) return;
    const handle = event.target.dataset?.handle;
    const inside = event.target === box || box.contains(event.target);
    const origin = point(event);
    frame.setPointerCapture(event.pointerId);
    if (rect && handle) drag = { mode: "resize", handle, start: { ...rect }, origin };
    else if (rect && inside) drag = { mode: "move", start: { ...rect }, origin };
    else drag = { mode: "draw", origin };
    event.preventDefault();
  }

  function onMove(event) {
    if (!drag) return;
    const now = point(event);
    if (drag.mode === "draw") {
      const next = normalise(drag.origin, now);
      rect = next.w < 0.004 && next.h < 0.004 ? null : next;
    } else if (drag.mode === "move") {
      rect = {
        ...drag.start,
        x: clamp(drag.start.x + now.x - drag.origin.x, 0, 1 - drag.start.w),
        y: clamp(drag.start.y + now.y - drag.origin.y, 0, 1 - drag.start.h),
      };
    } else {
      rect = resize(drag.start, drag.handle, now, drag.origin);
    }
    paint();
  }

  function onUp() {
    if (!drag) return;
    drag = null;
    // A stray click leaves a sliver; drop anything below the minimum size.
    if (rect && (rect.w < MIN || rect.h < MIN)) rect = null;
    paint();
  }

  function onKey(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (!rect || event.target !== frame) return;
    const step = event.shiftKey ? NUDGE * 5 : NUDGE;
    const dx = { ArrowLeft: -step, ArrowRight: step }[event.key] || 0;
    const dy = { ArrowUp: -step, ArrowDown: step }[event.key] || 0;
    if (!dx && !dy) return;
    event.preventDefault();
    if (event.altKey) {
      rect = {
        ...rect,
        w: clamp(rect.w + dx, MIN, 1 - rect.x),
        h: clamp(rect.h + dy, MIN, 1 - rect.y),
      };
    } else {
      rect = {
        ...rect,
        x: clamp(rect.x + dx, 0, 1 - rect.w),
        y: clamp(rect.y + dy, 0, 1 - rect.h),
      };
    }
    paint();
  }

  function bind() {
    dialog = $("#studio-region-modal");
    frame = $("#region-frame");
    image = $("#region-image");
    box = $("#region-box");
    readout = $("#region-readout");
    applyButton = $("#btn-region-apply");
    for (const name of HANDLES) {
      const handle = document.createElement("span");
      handle.className = `region-handle ${name}`;
      handle.dataset.handle = name;
      box.appendChild(handle);
    }
    frame.addEventListener("pointerdown", onDown);
    frame.addEventListener("pointermove", onMove);
    frame.addEventListener("pointerup", onUp);
    frame.addEventListener("pointercancel", onUp);
    dialog.addEventListener("keydown", onKey);
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) close();
    });
    image.addEventListener("load", paint);
    $("#btn-close-studio-region").addEventListener("click", close);
    $("#btn-region-cancel").addEventListener("click", close);
    $("#btn-region-clear").addEventListener("click", () => {
      rect = null;
      paint();
      frame.focus();
    });
    applyButton.addEventListener("click", () => {
      const done = session?.onApply;
      const result = rect
        ? {
          shape: "rect",
          x: round(rect.x),
          y: round(rect.y),
          w: round(rect.w),
          h: round(rect.h),
          source: session.source || "",
        }
        : null;
      close();
      if (done) done(result);
    });
  }

  function open({ url, source, region, onApply }) {
    if (!dialog) bind();
    session = { source, onApply };
    rect = region ? { x: region.x, y: region.y, w: region.w, h: region.h } : null;
    image.src = url;
    paint();
    dialog.classList.remove("hidden");
    if (typeof openStudioNestedDialog === "function") openStudioNestedDialog(dialog);
    setTimeout(() => frame.focus(), 0);
  }

  function close() {
    if (!dialog || dialog.classList.contains("hidden")) return;
    dialog.classList.add("hidden");
    drag = null;
    session = null;
    if (typeof closeStudioNestedDialog === "function") closeStudioNestedDialog(dialog);
  }

  window.StudioRegion = { open, close, describe, place };
})();
