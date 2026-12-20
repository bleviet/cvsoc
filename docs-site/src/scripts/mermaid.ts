// Render <pre class="mermaid"> blocks in the bahonavi colours, again when the
// theme changes, and make each diagram open in the zoom viewer on click.
import { makeZoomable } from "./diagram-zoom";

const palette = (dark: boolean) =>
  dark
    ? {
        background: "#0c1123",
        primaryColor: "#111833",
        primaryTextColor: "#d4deee",
        primaryBorderColor: "#00c8e6",
        secondaryColor: "#1a1530",
        tertiaryColor: "#0f1a2c",
        lineColor: "#7a8fa8",
        textColor: "#d4deee",
        noteBkgColor: "#2a1a24",
        noteTextColor: "#f3f6fc",
        noteBorderColor: "#dd2476",
        clusterBkg: "#0a0f1f",
        clusterBorder: "#4b5c76",
        actorBkg: "#111833",
        actorBorder: "#00c8e6",
        signalColor: "#b3c1d6",
      }
    : {
        background: "#f8fafd",
        primaryColor: "#f1f4fb",
        primaryTextColor: "#0d1120",
        primaryBorderColor: "#006ea3",
        secondaryColor: "#fdecef",
        tertiaryColor: "#e8f2f8",
        lineColor: "#3d5370",
        textColor: "#0d1120",
        noteBkgColor: "#fff1ec",
        noteTextColor: "#0d1120",
        noteBorderColor: "#dd2476",
        clusterBkg: "#eef2f9",
        clusterBorder: "#8798b2",
        actorBkg: "#f1f4fb",
        actorBorder: "#006ea3",
        signalColor: "#1b2840",
      };

// Diagram types whose SVG should keep its natural width attribute; the page
// CSS scales it down to the column, the zoom viewer shows it at full size.
const types = ["flowchart", "sequence", "class", "state", "er", "gantt", "journey", "gitGraph", "mindmap", "timeline", "block"];

export async function renderDiagrams() {
  const blocks = [...document.querySelectorAll<HTMLElement>("pre.mermaid")];
  if (!blocks.length) return;
  for (const b of blocks) b.dataset.src = b.textContent ?? "";
  const { default: mermaid } = await import("mermaid");

  let running = false;
  const render = async () => {
    if (running) return;
    running = true;
    const dark = document.documentElement.dataset.theme === "dark";
    mermaid.initialize({
      startOnLoad: false,
      theme: "base",
      darkMode: dark,
      fontFamily: "Manrope, system-ui, sans-serif",
      themeVariables: palette(dark),
      securityLevel: "strict",
      ...Object.fromEntries(types.map((k) => [k, { useMaxWidth: false }])),
    });
    for (const b of blocks) {
      b.removeAttribute("data-processed");
      b.textContent = b.dataset.src ?? "";
    }
    try {
      await mermaid.run({ nodes: blocks, suppressErrors: true });
    } finally {
      running = false;
    }
  };

  await render();
  for (const b of blocks) makeZoomable(b);
  new MutationObserver(render).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
}
