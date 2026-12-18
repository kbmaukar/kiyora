/* Browser-tab icon: pulses a glow around the spark while Kiyora is busy.
 * Favicons cannot run CSS or SMIL animation reliably, so busy state swaps
 * pre-rendered SVG frames on a timer and restores the stock links when idle. */
(() => {
  "use strict";

  const FRAMES = 8;
  const INTERVAL_MS = 220;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let timer = 0;
  let step = 0;
  let stock = [];
  let link = null;

  function frame(phase) {
    const wave = (1 - Math.cos(phase * Math.PI * 2)) / 2;
    const halo = (18 + wave * 14).toFixed(1);
    const glow = (0.22 + wave * 0.5).toFixed(2);
    const scale = (0.94 + wave * 0.14).toFixed(3);
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
      '<defs><linearGradient id="s" x1="0" y1="0" x2="1" y2="1">' +
      '<stop offset="0" stop-color="#6ee7b7"/><stop offset="1" stop-color="#67e8f9"/></linearGradient>' +
      '<radialGradient id="g"><stop offset="0" stop-color="#6ee7b7" stop-opacity="' + glow + '"/>' +
      '<stop offset="1" stop-color="#67e8f9" stop-opacity="0"/></radialGradient></defs>' +
      '<rect width="64" height="64" rx="14" fill="#0a0e14"/>' +
      '<circle cx="32" cy="32" r="' + halo + '" fill="url(#g)"/>' +
      '<path d="M8 22V8h14M42 8h14v14M56 42v14H42M22 56H8V42" fill="none" stroke="#e7eef7" stroke-width="4" stroke-linecap="square"/>' +
      '<path transform="translate(32 32) scale(' + scale + ') translate(-32 -32)" ' +
      'd="M32 15c1.3 9.6 7.4 15.7 17 17-9.6 1.3-15.7 7.4-17 17-1.3-9.6-7.4-15.7-17-17 9.6-1.3 15.7-7.4 17-17z" fill="url(#s)"/>' +
      "</svg>";
    return "data:image/svg+xml," + encodeURIComponent(svg);
  }

  const frames = Array.from({ length: FRAMES }, (_, index) => frame(index / FRAMES));

  function paint() {
    if (!link) return;
    // A fixed mid-glow frame when motion is reduced, so the tab still signals "busy".
    link.href = reduced.matches ? frames[Math.floor(FRAMES / 2)] : frames[step++ % FRAMES];
  }

  function start() {
    if (timer || link) return;
    stock = Array.from(document.querySelectorAll('link[rel~="icon"]'));
    link = document.createElement("link");
    link.rel = "icon";
    link.type = "image/svg+xml";
    stock.forEach((node) => node.remove());
    document.head.appendChild(link);
    paint();
    if (!reduced.matches) timer = window.setInterval(paint, INTERVAL_MS);
  }

  function stop() {
    if (timer) window.clearInterval(timer);
    timer = 0;
    step = 0;
    if (!link) return;
    link.remove();
    link = null;
    stock.forEach((node) => document.head.appendChild(node));
    stock = [];
  }

  window.KiyoraTabIcon = {
    setBusy(busy) {
      if (busy) start();
      else stop();
    },
  };
})();
