/* Offline masked-inpaint canvas. Unwired until T025 runtime qualification. */
((root, factory) => {
  const api = factory();
  root.KiyoraInpaint = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis, () => {
  const CONTRACT = "kiyora-editor-v1";
  const PROFILE = "sdxl_inpaint";
  const MAX_PIXELS = 1_048_576;
  const MAX_SIDE = 1536;
  const ALIGNMENT = 8;
  const MINIMUM_DIMENSION = 1;

  function geometry(width, height) {
    if (
      (typeof width !== "number" && typeof width !== "bigint") ||
      (typeof height !== "number" && typeof height !== "bigint")
    ) {
      return {
        valid: false,
        code: "EDITOR_IMAGE_SIZE_INVALID",
        detail: "Source dimensions must be integers.",
      };
    }
    const w = Number(width);
    const h = Number(height);
    if (
      !Number.isInteger(w) ||
      !Number.isInteger(h) ||
      w < MINIMUM_DIMENSION ||
      h < MINIMUM_DIMENSION
    ) {
      return {
        valid: false,
        code: "EDITOR_IMAGE_SIZE_INVALID",
        detail: "Source dimensions must be positive integers.",
      };
    }
    if (w > MAX_SIDE || h > MAX_SIDE || w * h > MAX_PIXELS) {
      return {
        valid: false,
        code: "EDITOR_IMAGE_TOO_LARGE",
        detail: `Image must be within ${MAX_SIDE}px per side and ${MAX_PIXELS} pixels.`,
      };
    }
    if (w % ALIGNMENT || h % ALIGNMENT) {
      return {
        valid: false,
        code: "EDITOR_LATENT_ALIGNMENT_UNSUPPORTED",
        detail: `Image and mask dimensions must be divisible by ${ALIGNMENT}.`,
      };
    }
    return { valid: true, width: w, height: h, pixels: w * h };
  }

  function validateGeometry(source, mask) {
    const sourceGeometry = geometry(source?.width, source?.height);
    if (!sourceGeometry.valid) return sourceGeometry;
    const maskGeometry = geometry(mask?.width, mask?.height);
    if (!maskGeometry.valid) return maskGeometry;
    if (
      sourceGeometry.width !== maskGeometry.width ||
      sourceGeometry.height !== maskGeometry.height
    ) {
      return {
        valid: false,
        code: "EDITOR_IMAGE_SIZE_CHANGED",
        detail: "Mask dimensions must equal the upright source dimensions.",
      };
    }
    return sourceGeometry;
  }

  function maskHasEditPixels(data) {
    for (let index = 0; index < data.length; index += 4) {
      if (
        data[index] > 0 ||
        data[index + 1] > 0 ||
        data[index + 2] > 0
      ) {
        return true;
      }
    }
    return false;
  }

  function buildPayload({
    prompt,
    sourceUploadId,
    maskUploadId,
    width,
    height,
  }) {
    const dimensions = validateGeometry(
      { width, height },
      { width, height },
    );
    if (!dimensions.valid) return { valid: false, error: dimensions };
    if (
      typeof sourceUploadId !== "string" ||
      !sourceUploadId.trim() ||
      typeof maskUploadId !== "string" ||
      !maskUploadId.trim()
    ) {
      return {
        valid: false,
        error: {
          valid: false,
          code: "EDITOR_UPLOAD_ID_INVALID",
          detail: "Source and mask upload IDs are required.",
        },
      };
    }
    return {
      valid: true,
      value: {
        contract: CONTRACT,
        profile: PROFILE,
        prompt: String(prompt || ""),
        editor: {
          operation: "inpaint",
          source: {
            upload_id: sourceUploadId.trim(),
            width: dimensions.width,
            height: dimensions.height,
          },
          mask: {
            upload_id: maskUploadId.trim(),
            width: dimensions.width,
            height: dimensions.height,
            polarity: "white-edits-black-preserves",
            coordinate_space: "upright-canvas-pixels",
          },
          geometry: {
            canvas: {
              width: dimensions.width,
              height: dimensions.height,
            },
            source_offset: { x: 0, y: 0 },
          },
        },
      },
    };
  }

  class InpaintCanvas {
    constructor({
      sourceCanvas,
      maskCanvas,
      width,
      height,
      brushSize = 40,
      strength = 255,
      onChange = () => {},
      onCancel = () => {},
    }) {
      const dimensions = geometry(width, height);
      if (!dimensions.valid) throw new Error(dimensions.detail);
      if (!sourceCanvas?.getContext || !maskCanvas?.getContext) {
        throw new Error("Source and mask canvases are required.");
      }
      this.sourceCanvas = sourceCanvas;
      this.maskCanvas = maskCanvas;
      this.width = dimensions.width;
      this.height = dimensions.height;
      this.sourceContext = sourceCanvas.getContext("2d");
      this.maskContext = maskCanvas.getContext("2d");
      if (!this.sourceContext || !this.maskContext) {
        throw new Error("Canvas 2D contexts are unavailable.");
      }
      this.brushSize = brushSize;
      this.strength = strength;
      this.onChange = onChange;
      this.onCancel = onCancel;
      this.drawing = false;
      this.pointerId = null;
      this.lastPoint = null;
      this.keyboardPoint = {
        x: Math.floor(this.width / 2),
        y: Math.floor(this.height / 2),
      };
      this.initialMask = null;
      if (
        this.sourceCanvas.width !== this.width ||
        this.sourceCanvas.height !== this.height
      ) {
        this.sourceCanvas.width = this.width;
        this.sourceCanvas.height = this.height;
      }
      if (
        this.maskCanvas.width !== this.width ||
        this.maskCanvas.height !== this.height
      ) {
        this.maskCanvas.width = this.width;
        this.maskCanvas.height = this.height;
      }
      this.maskCanvas.tabIndex = 0;
      this.maskCanvas.setAttribute(
        "aria-label",
        "Inpaint mask. Arrow keys move the brush; Space paints; bracket keys resize the brush.",
      );
      this.maskCanvas.setAttribute("role", "img");
      this.maskCanvas.style.touchAction = "none";
      this.clearMask(false);
      this.bind();
    }

    bind() {
      this.maskCanvas.addEventListener("pointerdown", (event) => {
        if (
          this.pointerId !== null ||
          event.isPrimary === false ||
          (event.pointerType === "mouse" && event.button !== 0)
        ) {
          return;
        }
        this.maskCanvas.focus();
        this.drawing = true;
        this.pointerId = event.pointerId;
        this.lastPoint = this.pointerPoint(event);
        this.maskCanvas.setPointerCapture?.(event.pointerId);
        this.paint(this.lastPoint, this.lastPoint);
      });
      this.maskCanvas.addEventListener("pointermove", (event) => {
        if (!this.drawing || event.pointerId !== this.pointerId) return;
        const point = this.pointerPoint(event);
        this.paint(this.lastPoint, point);
        this.lastPoint = point;
      });
      for (const eventName of [
        "pointerup",
        "pointercancel",
        "lostpointercapture",
      ]) {
        this.maskCanvas.addEventListener(eventName, (event) => {
          if (event.pointerId !== this.pointerId) return;
          this.endPointer(event.pointerId);
        });
      }
      this.maskCanvas.addEventListener("keydown", (event) => {
        const step = event.shiftKey ? 10 : 1;
        const next = { ...this.keyboardPoint };
        if (event.key === "ArrowLeft") next.x -= step;
        else if (event.key === "ArrowRight") next.x += step;
        else if (event.key === "ArrowUp") next.y -= step;
        else if (event.key === "ArrowDown") next.y += step;
        else if (event.key === "[" || event.key === "]") {
          this.setBrushSize(this.brushSize + (event.key === "]" ? 2 : -2));
          event.preventDefault();
          this.announceState();
          return;
        } else if (event.key !== " " && event.key !== "Enter") {
          return;
        }
        event.preventDefault();
        this.keyboardPoint = this.clampPoint(next);
        this.announceState();
        if (event.key === " " || event.key === "Enter") {
          this.paint(this.keyboardPoint, this.keyboardPoint);
        }
      });
    }

    announceState() {
      this.maskCanvas.setAttribute(
        "aria-description",
        `Brush at ${this.keyboardPoint.x}, ${this.keyboardPoint.y}; ` +
          `size ${this.brushSize}; edit weight ${this.strength}.`,
      );
      this.onChange(this.snapshot());
    }

    endPointer(pointerId = this.pointerId) {
      if (pointerId === null || pointerId !== this.pointerId) return;
      this.drawing = false;
      this.lastPoint = null;
      this.pointerId = null;
      if (this.maskCanvas.hasPointerCapture?.(pointerId)) {
        try {
          this.maskCanvas.releasePointerCapture?.(pointerId);
        } catch {
          /* A browser may already have released capture during pointercancel. */
        }
      }
    }

    clampPoint(point) {
      return {
        x: Math.max(0, Math.min(this.width - 1, Math.round(point.x))),
        y: Math.max(0, Math.min(this.height - 1, Math.round(point.y))),
      };
    }

    pointerPoint(event) {
      const rect = this.maskCanvas.getBoundingClientRect();
      const scaleX = this.width / rect.width;
      const scaleY = this.height / rect.height;
      return this.clampPoint({
        x: (event.clientX - rect.left) * scaleX,
        y: (event.clientY - rect.top) * scaleY,
      });
    }

    setBrushSize(value) {
      const numeric = Number(value);
      this.brushSize = Math.max(
        2,
        Math.min(Math.max(this.width, this.height), Math.round(numeric)),
      );
      return this.brushSize;
    }

    setStrength(value) {
      const numeric = Number(value);
      this.strength = Math.max(1, Math.min(255, Math.round(numeric)));
      return this.strength;
    }

    paint(from, to) {
      const shade = this.strength;
      const gray = `rgb(${shade}, ${shade}, ${shade})`;
      this.maskContext.save();
      this.maskContext.globalAlpha = 1;
      this.maskContext.strokeStyle = gray;
      this.maskContext.fillStyle = gray;
      this.maskContext.lineWidth = this.brushSize;
      this.maskContext.lineCap = "round";
      this.maskContext.lineJoin = "round";
      this.maskContext.beginPath();
      this.maskContext.moveTo(from.x, from.y);
      this.maskContext.lineTo(to.x, to.y);
      this.maskContext.stroke();
      this.maskContext.beginPath();
      this.maskContext.arc(
        to.x,
        to.y,
        this.brushSize / 2,
        0,
        Math.PI * 2,
      );
      this.maskContext.fill();
      this.maskContext.restore();
      this.announceState();
    }

    drawSource(source) {
      this.sourceContext.clearRect(0, 0, this.width, this.height);
      this.sourceContext.drawImage(source, 0, 0, this.width, this.height);
      this.sourceCanvas.dataset.sourceRevision =
        `${this.width}x${this.height}:${Date.now()}`;
    }

    clearMask(notify = true) {
      this.endPointer();
      this.maskContext.save();
      this.maskContext.globalAlpha = 1;
      this.maskContext.fillStyle = "rgb(0, 0, 0)";
      this.maskContext.fillRect(0, 0, this.width, this.height);
      this.maskContext.restore();
      if (notify) this.onChange(this.snapshot());
    }

    reset() {
      this.endPointer();
      this.clearMask(false);
      this.brushSize = 40;
      this.strength = 255;
      this.keyboardPoint = {
        x: Math.floor(this.width / 2),
        y: Math.floor(this.height / 2),
      };
      this.onChange(this.snapshot());
    }

    cancel() {
      this.endPointer();
      this.reset();
      this.onCancel();
    }

    snapshot() {
      const pixels = this.maskContext.getImageData(
        0,
        0,
        this.width,
        this.height,
      ).data;
      return {
        width: this.width,
        height: this.height,
        empty: !maskHasEditPixels(pixels),
        brushSize: this.brushSize,
        strength: this.strength,
        cursor: { ...this.keyboardPoint },
      };
    }

    maskPixels() {
      return this.maskContext.getImageData(
        0,
        0,
        this.width,
        this.height,
      ).data;
    }

    async maskBlob() {
      if (this.snapshot().empty) {
        throw new Error("Mask must contain at least one non-black edit pixel.");
      }
      if (typeof this.maskCanvas.toBlob !== "function") {
        throw new Error("PNG mask export is unavailable in this browser.");
      }
      const blob = await new Promise((resolve) => {
        this.maskCanvas.toBlob(resolve, "image/png");
      });
      if (!blob) throw new Error("Could not create the mask PNG.");
      return blob;
    }
  }

  return {
    CONTRACT,
    PROFILE,
    ALIGNMENT,
    MAX_PIXELS,
    MAX_SIDE,
    InpaintCanvas,
    buildPayload,
    geometry,
    maskHasEditPixels,
    validateGeometry,
  };
});
