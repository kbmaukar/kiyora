const fs = require("fs");
const path = require("path");

const api = require(path.join(__dirname, "..", "static", "editor-inpaint.js"));

class ClassList {
  add() {}
  remove() {}
}

class Context {
  constructor(canvas) {
    this.canvas = canvas;
    this.lastStroke = null;
    this.lastArc = null;
  }

  clearRect() {
    this.canvas.pixels.fill(0);
  }

  drawImage(source) {
    this.canvas.lastSource = source;
  }

  save() {}
  restore() {}
  beginPath() {}
  moveTo(x, y) {
    this.lastMove = [x, y];
  }
  lineTo(x, y) {
    this.lastLine = [x, y];
  }
  stroke() {
    this.lastStroke = { from: this.lastMove, to: this.lastLine };
  }
  arc(x, y, radius) {
    this.lastArc = { x, y, radius };
  }
  fill() {
    if (this.fillStyle === "rgb(0, 0, 0)" && !this.lastArc) {
      return;
    }
    if (this.lastArc) {
      const shade = this.fillStyle.match(/\d+/g)?.map(Number)[0] || 0;
      const x = Math.max(0, Math.round(this.lastArc.x));
      const y = Math.max(0, Math.round(this.lastArc.y));
      const offset = (y * this.canvas.width + x) * 4;
      this.canvas.pixels[offset] = shade;
      this.canvas.pixels[offset + 1] = shade;
      this.canvas.pixels[offset + 2] = shade;
      this.canvas.pixels[offset + 3] = 255;
    }
  }
  fillRect(_x, _y, width, height) {
    const shade = this.fillStyle === "rgb(0, 0, 0)" ? 0 : 255;
    for (let index = 0; index < width * height; index += 1) {
      const offset = index * 4;
      this.canvas.pixels[offset] = shade;
      this.canvas.pixels[offset + 1] = shade;
      this.canvas.pixels[offset + 2] = shade;
      this.canvas.pixels[offset + 3] = 255;
    }
  }
  getImageData(_x, _y, width, height) {
    return { data: this.canvas.pixels.slice(0, width * height * 4) };
  }
}

class Canvas {
  constructor(rect = { left: 0, top: 0, width: 320, height: 240 }) {
    this.listeners = {};
    this.attributes = {};
    this.classList = new ClassList();
    this.style = {};
    this.dataset = {};
    this.rect = rect;
    this._width = 0;
    this._height = 0;
    this.context = new Context(this);
  }
  get width() { return this._width; }
  set width(value) {
    this._width = value;
    this.pixels = new Uint8ClampedArray(value * this.height * 4);
  }
  get height() { return this._height; }
  set height(value) {
    this._height = value;
    this.pixels = new Uint8ClampedArray(this.width * value * 4);
  }
  getContext() { return this.context; }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getBoundingClientRect() { return this.rect; }
  focus() { this.focused = true; }
  setPointerCapture(id) { this.captured = id; }
  hasPointerCapture(id) { return this.captured === id; }
  releasePointerCapture(id) { if (this.captured === id) this.captured = null; }
}

function editorFixture(rect) {
  const source = new Canvas(rect);
  const mask = new Canvas(rect);
  const editor = new api.InpaintCanvas({
    sourceCanvas: source,
    maskCanvas: mask,
    width: 640,
    height: 480,
  });
  return { editor, source, mask };
}

{
  for (const [width, height, valid] of [
    [640, 480, true],
    [639, 480, false],
    [1536, 680, true],
    [1536, 688, false],
    [1544, 8, false],
  ]) {
    const result = api.geometry(width, height);
    if (result.valid !== valid) {
      throw new Error(`geometry unexpectedly ${result.valid} for ${width}x${height}`);
    }
  }
  const mismatch = api.validateGeometry(
    { width: 640, height: 480 },
    { width: 632, height: 480 },
  );
  if (mismatch.code !== "EDITOR_IMAGE_SIZE_CHANGED") {
    throw new Error("mask/source geometry mismatch was not rejected");
  }
}

{
  const fixture = JSON.parse(
    fs.readFileSync(
      path.join(__dirname, "fixtures", "editor_capability_contract.json"),
      "utf8",
    ),
  );
  const payload = api.buildPayload({
    prompt: fixture.request.prompt,
    sourceUploadId: "source-upload",
    maskUploadId: "mask-upload",
    width: 640,
    height: 480,
  });
  if (!payload.valid || JSON.stringify(payload.value) !== JSON.stringify(fixture.request)) {
    throw new Error("literal payload builder output differs from editor contract");
  }
  for (const malformed of ["64", 64.5, null, undefined, {}, Infinity]) {
    const invalid = api.buildPayload({
      prompt: fixture.request.prompt,
      sourceUploadId: "source-upload",
      maskUploadId: "mask-upload",
      width: malformed,
      height: 64,
    });
    if (invalid.valid) throw new Error(`malformed width ${String(malformed)} was accepted`);
  }
  const numeric = api.buildPayload({
    prompt: fixture.request.prompt,
    sourceUploadId: " source-upload ",
    maskUploadId: " mask-upload ",
    width: 640,
    height: 480,
  });
  if (
    typeof numeric.value.editor.source.width !== "number" ||
    typeof numeric.value.editor.mask.height !== "number" ||
    numeric.value.editor.geometry.canvas.width !== 640 ||
    numeric.value.editor.source.upload_id !== "source-upload"
  ) {
    throw new Error("validated payload did not contain normalized literal types");
  }
}

{
  const { editor, source, mask } = editorFixture();
  const sourceBefore = {
    revision: source.dataset.sourceRevision,
    data: new Uint8ClampedArray(source.pixels),
  };
  if (!editor.snapshot().empty) throw new Error("new mask was not empty");
  mask.listeners.pointerdown({
    clientX: 80,
    clientY: 60,
    pointerId: 1,
  });
  const point = mask.context.lastArc;
  if (point.x !== 160 || point.y !== 120) {
    throw new Error(`downscaled pointer mapped to ${point.x},${point.y}`);
  }
  if (editor.snapshot().empty) throw new Error("paint did not add an edit pixel");
  if (
    source.dataset.sourceRevision !== sourceBefore.revision ||
    source.pixels.some((value, index) => value !== sourceBefore.data[index])
  ) {
    throw new Error("mask painting changed the source canvas");
  }
  const pixel = mask.pixels[(120 * 640 + 160) * 4];
  if (pixel !== 255 || mask.pixels[(120 * 640 + 160) * 4 + 3] !== 255) {
    throw new Error("white edit was not opaque");
  }

  editor.clearMask();
  if (!editor.snapshot().empty) throw new Error("clear mask did not restore black");
  editor.setStrength(128);
  mask.listeners.pointerdown({
    clientX: 160,
    clientY: 120,
    pointerId: 2,
  });
  const soft = mask.pixels[(240 * 640 + 320) * 4];
  if (soft !== 128) throw new Error(`soft mask weight was ${soft}, not 128`);
  mask.listeners.pointerup({ pointerId: 2 });
  const clamped = editor.pointerPoint({ clientX: -100, clientY: 1000 });
  if (clamped.x !== 0 || clamped.y !== 479) {
    throw new Error(`pointer bounds clamped to ${clamped.x},${clamped.y}`);
  }
}

{
  const { editor, mask } = editorFixture();
  let changes = 0;
  editor.onChange = () => { changes += 1; };
  mask.listeners.pointerdown({
    clientX: 4,
    clientY: 4,
    pointerId: 1,
    pointerType: "touch",
    isPrimary: true,
    button: 0,
  });
  mask.listeners.pointerdown({
    clientX: 28,
    clientY: 28,
    pointerId: 2,
    pointerType: "touch",
    isPrimary: false,
    button: 0,
  });
  const secondDownChanges = changes;
  mask.listeners.pointermove({
    clientX: 6,
    clientY: 6,
    pointerId: 1,
  });
  if (changes !== secondDownChanges + 1) {
    throw new Error("second pointer affected the owner drawing sequence");
  }
  if (
    mask.context.lastStroke.from[0] !== 8 ||
    mask.context.lastStroke.from[1] !== 8 ||
    mask.context.lastStroke.to[0] !== 12 ||
    mask.context.lastStroke.to[1] !== 12
  ) {
    throw new Error("secondary pointer caused an unintended diagonal");
  }
  mask.listeners.pointerup({ pointerId: 2 });
  if (editor.pointerId !== 1 || !editor.drawing) {
    throw new Error("secondary pointer-up ended the primary owner");
  }
  mask.listeners.pointermove({
    clientX: 8,
    clientY: 8,
    pointerId: 2,
  });
  if (changes !== secondDownChanges + 1) {
    throw new Error("secondary pointer-move painted on the owned stroke");
  }
  mask.listeners.pointerup({ pointerId: 1 });
  if (editor.pointerId !== null || editor.drawing) {
    throw new Error("primary pointer-up did not release ownership");
  }
  mask.listeners.pointerdown({
    clientX: 12,
    clientY: 12,
    pointerId: 3,
    pointerType: "mouse",
    isPrimary: true,
    button: 2,
  });
  if (editor.pointerId !== null) {
    throw new Error("non-left mouse button acquired pointer ownership");
  }
  mask.listeners.pointerdown({
    clientX: 12,
    clientY: 12,
    pointerId: 4,
    pointerType: "touch",
    isPrimary: true,
  });
  editor.clearMask();
  if (editor.pointerId !== null || editor.drawing) {
    throw new Error("clear did not terminate pointer ownership");
  }
}

{
  const { editor, mask } = editorFixture({
    left: 100,
    top: 50,
    width: 1280,
    height: 960,
  });
  mask.listeners.pointerdown({
    clientX: 420,
    clientY: 290,
    pointerId: 7,
  });
  if (mask.context.lastArc.x !== 160 || mask.context.lastArc.y !== 120) {
    throw new Error("zoomed/2x display pointer coordinates were not normalized");
  }
  mask.listeners.pointerup({ pointerId: 7 });
  editor.keyboardPoint = { x: 320, y: 240 };
  mask.listeners.keydown({
    key: "ArrowRight",
    shiftKey: true,
    preventDefault() {},
  });
  mask.listeners.keydown({
    key: " ",
    shiftKey: false,
    preventDefault() {},
  });
  if (
    editor.keyboardPoint.x !== 330 ||
    editor.keyboardPoint.y !== 240 ||
    mask.context.lastArc.x !== 330 ||
    mask.context.lastArc.y !== 240
  ) {
    throw new Error("keyboard brush coordinates did not follow upright pixels");
  }
  const description = mask.attributes["aria-description"];
  if (!description.includes("330, 240") || !description.includes("size 40")) {
    throw new Error("keyboard cursor and size were not announced before painting");
  }
}

{
  const { editor, mask } = editorFixture();
  editor.setBrushSize(73);
  editor.setStrength(91);
  editor.reset();
  if (
    editor.brushSize !== 40 ||
    editor.strength !== 255 ||
    !editor.snapshot().empty
  ) {
    throw new Error("reset did not restore the local initial state");
  }
  editor.cancel();
  if (!editor.snapshot().empty) throw new Error("cancel left edit pixels");
  if (editor.pointerId !== null || editor.drawing) {
    throw new Error("cancel left pointer ownership active");
  }
  if (!mask.attributes["aria-label"].includes("Arrow keys")) {
    throw new Error("mask keyboard instructions are missing");
  }
}

console.log("T025 inpaint geometry, mask, payload and coordinate fixture: PASS");
