// Full-screen viewer for diagrams. On the page a diagram is scaled down to
// fit the column; a click (or Enter/Space) opens it in a dialog where it can
// be zoomed (wheel, pinch, buttons, + and - keys) and dragged around.

const MIN = 0.1;
const MAX = 8;

let dialog: HTMLDialogElement | null = null;

function naturalSize(svg: SVGSVGElement) {
  const vb = svg.viewBox?.baseVal;
  if (vb && vb.width && vb.height) return { w: vb.width, h: vb.height };
  const r = svg.getBoundingClientRect();
  return { w: r.width || 800, h: r.height || 600 };
}

function button(label: string, title: string, action: string) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "dz-btn";
  b.dataset.action = action;
  b.title = title;
  b.setAttribute("aria-label", title);
  b.textContent = label;
  return b;
}

function buildDialog() {
  const d = document.createElement("dialog");
  d.className = "dz";
  d.setAttribute("aria-label", "Diagram viewer");
  d.tabIndex = -1;

  const bar = document.createElement("div");
  bar.className = "dz-bar";
  const level = document.createElement("span");
  level.className = "dz-level";
  level.setAttribute("aria-live", "polite");
  bar.append(
    button("−", "Zoom out (-)", "out"),
    level,
    button("+", "Zoom in (+)", "in"),
    button("Fit", "Fit to screen (0)", "fit"),
    button("1:1", "Actual size (1)", "actual"),
    button("✕", "Close (Esc)", "close"),
  );

  const stage = document.createElement("div");
  stage.className = "dz-stage";
  const canvas = document.createElement("div");
  canvas.className = "dz-canvas";
  stage.append(canvas);

  const hint = document.createElement("p");
  hint.className = "dz-hint";
  hint.textContent = "Scroll or pinch to zoom · drag to move · Esc to close";

  d.append(bar, stage, hint);
  document.body.append(d);

  // View state: canvas is translated by (x, y) and scaled by s.
  let s = 1, x = 0, y = 0, w = 1, h = 1;
  const apply = () => {
    canvas.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
    level.textContent = `${Math.round(s * 100)}%`;
  };
  const zoomAt = (factor: number, cx: number, cy: number) => {
    const next = Math.min(MAX, Math.max(MIN, s * factor));
    const r = stage.getBoundingClientRect();
    const px = cx - r.left, py = cy - r.top;
    x = px - ((px - x) * next) / s;
    y = py - ((py - y) * next) / s;
    s = next;
    apply();
  };
  const zoomCenter = (factor: number) => {
    const r = stage.getBoundingClientRect();
    zoomAt(factor, r.left + r.width / 2, r.top + r.height / 2);
  };
  const place = (scale: number) => {
    const r = stage.getBoundingClientRect();
    s = scale;
    x = (r.width - w * s) / 2;
    y = Math.max(0, (r.height - h * s) / 2);
    apply();
  };
  const fit = () => {
    const r = stage.getBoundingClientRect();
    place(Math.min(MAX, Math.max(MIN, Math.min((r.width - 48) / w, (r.height - 48) / h, 2))));
  };

  bar.addEventListener("click", (e) => {
    const action = (e.target as HTMLElement).closest<HTMLElement>("[data-action]")?.dataset.action;
    if (action === "in") zoomCenter(1.25);
    else if (action === "out") zoomCenter(0.8);
    else if (action === "fit") fit();
    else if (action === "actual") place(1);
    else if (action === "close") d.close();
  });

  stage.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      zoomAt(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), e.clientX, e.clientY);
    },
    { passive: false },
  );

  // Drag to pan; two pointers pinch to zoom.
  const pointers = new Map<number, { x: number; y: number }>();
  let pinch = 0;
  stage.addEventListener("pointerdown", (e) => {
    stage.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    stage.classList.add("dragging");
  });
  stage.addEventListener("pointermove", (e) => {
    const prev = pointers.get(e.pointerId);
    if (!prev) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (pinch) zoomAt(dist / pinch, (a.x + b.x) / 2, (a.y + b.y) / 2);
      pinch = dist;
    } else {
      x += e.clientX - prev.x;
      y += e.clientY - prev.y;
      apply();
    }
  });
  const release = (e: PointerEvent) => {
    pointers.delete(e.pointerId);
    pinch = 0;
    if (!pointers.size) stage.classList.remove("dragging");
  };
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);
  stage.addEventListener("dblclick", (e) => zoomAt(2, e.clientX, e.clientY));

  d.addEventListener("keydown", (e) => {
    if (e.key === "+" || e.key === "=") zoomCenter(1.25);
    else if (e.key === "-" || e.key === "_") zoomCenter(0.8);
    else if (e.key === "0") fit();
    else if (e.key === "1") place(1);
    else return;
    e.preventDefault();
  });
  // Click on the backdrop (outside the dialog box) closes it.
  d.addEventListener("click", (e) => {
    if (e.target === d) d.close();
  });
  d.addEventListener("close", () => {
    canvas.replaceChildren();
    document.documentElement.classList.remove("dz-open");
  });

  return Object.assign(d, {
    openWith(svg: SVGSVGElement) {
      ({ w, h } = naturalSize(svg));
      const copy = svg.cloneNode(true) as SVGSVGElement;
      // Keep the style attribute: Mermaid puts the diagram's colours there
      // as CSS variables. Only lift the width limit.
      copy.style.maxWidth = "none";
      copy.setAttribute("width", String(w));
      copy.setAttribute("height", String(h));
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      canvas.replaceChildren(copy);
      document.documentElement.classList.add("dz-open");
      d.showModal();
      // Focus the viewer, not its first button, so no focus ring shows on
      // open; the keys (+, -, 0, 1, Esc) work from here.
      d.focus();
      fit();
    },
  });
}

export function makeZoomable(block: HTMLElement) {
  if (block.dataset.zoomable) return;
  block.dataset.zoomable = "true";
  block.tabIndex = 0;
  block.setAttribute("role", "button");
  block.setAttribute("aria-label", "Diagram. Press Enter to open it full screen.");
  block.title = "Click to enlarge";
  const open = () => {
    const svg = block.querySelector("svg");
    if (!svg) return;
    dialog ??= buildDialog();
    (dialog as HTMLDialogElement & { openWith(svg: SVGSVGElement): void }).openWith(svg);
  };
  block.addEventListener("click", open);
  block.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      open();
    }
  });
}
