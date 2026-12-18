/* Draggable pane widths for the Create and Studio three-column layouts.
   Widths are CSS variables on the grid (--pane-a, --pane-c), clamped to a
   range and remembered per view. Handles are plain separators: drag, arrow
   keys (Shift = larger steps), Home/End for the limits, double-click to reset. */
(() => {
  const STORAGE_KEY = "kiyora_panes";
  const MIN_CENTER = 360;
  const LAYOUTS = [
    {
      id: "create",
      selector: "#view-create",
      a: { label: "Resize composer", min: 240, max: 520, fallback: 288 },
      c: { label: "Resize side panel", min: 260, max: 560, fallback: 320 },
    },
    {
      id: "studio",
      selector: ".studio-grid",
      a: { label: "Resize project rail", min: 200, max: 420, fallback: 240 },
      c: { label: "Resize inspector", min: 280, max: 560, fallback: 320 },
    },
  ];

  function readStore() {
    try {
      const data = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "{}");
      return data && typeof data === "object" ? data : {};
    } catch {
      return {};
    }
  }

  function writeStore(store) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    } catch {
      /* Widths still apply for this page load. */
    }
  }

  function clampWidth(value, spec, other, total) {
    const room = total - other - MIN_CENTER;
    const upper = Math.max(spec.min, Math.min(spec.max, room));
    return Math.round(Math.max(spec.min, Math.min(upper, value)));
  }

  function setup(layout) {
    const grid = document.querySelector(layout.selector);
    if (!grid) return;
    const store = readStore();
    const saved = store[layout.id] || {};
    const sizes = {
      a: Number(saved.a) || layout.a.fallback,
      c: Number(saved.c) || layout.c.fallback,
    };
    grid.classList.add("has-resizers");

    const handles = {};
    const apply = () => {
      const total = grid.clientWidth || window.innerWidth;
      sizes.a = clampWidth(sizes.a, layout.a, sizes.c, total);
      sizes.c = clampWidth(sizes.c, layout.c, sizes.a, total);
      grid.style.setProperty("--pane-a", `${sizes.a}px`);
      grid.style.setProperty("--pane-c", `${sizes.c}px`);
      for (const key of ["a", "c"]) {
        const spec = layout[key];
        const handle = handles[key];
        handle.setAttribute("aria-valuenow", String(sizes[key]));
        handle.setAttribute("aria-valuemin", String(spec.min));
        handle.setAttribute("aria-valuemax", String(spec.max));
      }
    };
    const save = () => {
      const next = readStore();
      next[layout.id] = { a: sizes.a, c: sizes.c };
      writeStore(next);
    };
    const setSize = (key, value) => {
      sizes[key] = value;
      apply();
    };

    for (const key of ["a", "c"]) {
      const spec = layout[key];
      const handle = document.createElement("div");
      handle.className = "pane-resizer";
      handle.dataset.edge = key === "a" ? "start" : "end";
      handle.setAttribute("role", "separator");
      handle.setAttribute("aria-orientation", "vertical");
      handle.setAttribute("aria-label", spec.label);
      handle.tabIndex = 0;
      handles[key] = handle;

      handle.addEventListener("pointerdown", (event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        try {
          handle.setPointerCapture(event.pointerId);
        } catch {
          /* Synthetic pointers cannot be captured; the drag still works. */
        }
        const startX = event.clientX;
        const startSize = sizes[key];
        const direction = key === "a" ? 1 : -1;
        document.body.classList.add("pane-dragging");
        handle.classList.add("dragging");
        const move = (moveEvent) => {
          setSize(key, startSize + direction * (moveEvent.clientX - startX));
        };
        const stop = () => {
          handle.removeEventListener("pointermove", move);
          handle.removeEventListener("pointerup", stop);
          handle.removeEventListener("pointercancel", stop);
          document.body.classList.remove("pane-dragging");
          handle.classList.remove("dragging");
          save();
        };
        handle.addEventListener("pointermove", move);
        handle.addEventListener("pointerup", stop);
        handle.addEventListener("pointercancel", stop);
      });

      handle.addEventListener("keydown", (event) => {
        const step = event.shiftKey ? 48 : 16;
        const direction = key === "a" ? 1 : -1;
        let next = null;
        if (event.key === "ArrowRight") next = sizes[key] + direction * step;
        else if (event.key === "ArrowLeft") next = sizes[key] - direction * step;
        else if (event.key === "Home") next = spec.min;
        else if (event.key === "End") next = spec.max;
        if (next === null) return;
        event.preventDefault();
        setSize(key, next);
        save();
      });

      handle.addEventListener("dblclick", () => {
        setSize(key, spec.fallback);
        save();
      });
      grid.appendChild(handle);
    }

    apply();
    window.addEventListener("resize", apply);
  }

  for (const layout of LAYOUTS) setup(layout);
})();
