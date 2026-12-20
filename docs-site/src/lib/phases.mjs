// Phase data for the landing page's learning path and the phase bar on every
// page that belongs to a phase. Derived from pages.mjs.
import { pages, phases, tracks, pageUrl } from "../../pages.mjs";

export { tracks };

const columns = [
  { id: "tutorials", label: "Learn", kind: "tutorial" },
  { id: "explanation", label: "Understand", kind: "explanation" },
  { id: "how-to", label: "Do", kind: "howto" },
  { id: "reference", label: "Look up", kind: "reference" },
];

export function phaseRows(base) {
  const link = (p, label = p.label) => ({ label, href: base + pageUrl(p), id: `${p.section}/${p.slug}` });
  return phases.map((phase, index) => {
    const cells = columns.map((c) => {
      const items = pages.filter((p) => p.phase === phase.id && p.section === c.id).map((p) => link(p));
      // Project READMEs that are tutorials also count as the project page.
      if (c.id === "reference") {
        for (const p of pages.filter((p) => p.phase === phase.id && p.alsoInProjects)) items.push(link(p, p.alsoInProjects));
      }
      return { ...c, items };
    });
    return {
      ...phase,
      index,
      cells,
      start: cells[0].items[0] ?? cells[3].items[0],
      name: phase.title.replace(/^Phase [^:]+:\s*/, "").replace(/\s*\(.*\)$/, ""),
      track: tracks.find((t) => t.id === phase.track),
    };
  });
}

// The phase a page belongs to (by its content id, e.g. "tutorials/phase3-…").
export function phaseOfPage(id, base) {
  const page = pages.find((p) => `${p.section}/${p.slug}` === id);
  if (!page?.phase) return null;
  const rows = phaseRows(base);
  const i = rows.findIndex((r) => r.id === page.phase);
  return { row: rows[i], prev: rows[i - 1] ?? null, next: rows[i + 1] ?? null, total: rows.length };
}
