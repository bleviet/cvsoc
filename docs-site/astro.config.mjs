// Starlight site for the cvsoc tutorial series.
// Content comes from ../docs and ../<project>/doc (copied by
// scripts/prepare-content.mjs); the page list and sidebar come from pages.mjs.
import { defineConfig } from "astro/config";
import starlight from "@astrojs/starlight";
import fs from "node:fs";
import { pages, sections } from "./pages.mjs";

// Code languages Shiki does not ship: TextMate grammars in src/grammars/.
const grammar = (name) =>
  JSON.parse(fs.readFileSync(new URL(`./src/grammars/${name}.tmLanguage.json`, import.meta.url), "utf8"));
const extraLangs = ["dts", "gdb", "kconfig", "armasm", "ld", "u-boot"].map(grammar);

// GitHub Pages serves the site at https://bleviet.github.io/cvsoc/.
// Override both for another host, e.g. DOCS_SITE=https://docs.example.com DOCS_BASE=/
const site = process.env.DOCS_SITE ?? "https://bleviet.github.io";
// WORKBENCH=1 builds the local site with Run buttons (../workbench).
const workbench = process.env.WORKBENCH === "1";
const base = process.env.DOCS_BASE ?? (workbench ? "/" : "/cvsoc");

const sidebarFor = (section) =>
  section.groups.map((group) => {
    const items = pages
      .filter((p) => p.section === section.id && p.group === group.id)
      .map((p) => ({ slug: `${p.section}/${p.slug}`, label: p.label }));
    if (section.id === "reference" && group.id === "projects") {
      // Project READMEs that are tutorials are listed here as well.
      for (const p of pages.filter((p) => p.alsoInProjects)) {
        items.push({ slug: `${p.section}/${p.slug}`, label: p.alsoInProjects });
      }
      items.sort((a, b) => a.label.localeCompare(b.label, "en", { numeric: true }));
    }
    return { label: group.label, collapsed: group.collapsed ?? section.id !== "tutorials", items };
  });

export default defineConfig({
  site,
  base,
  outDir: workbench ? "../workbench/.site" : "./dist",
  // No telemetry, no requests to other sites at run time: fonts, search and
  // the diagram renderer are all served from the site itself.
  telemetry: false,
  integrations: [
    starlight({
      title: "cvsoc",
      description:
        "Cyclone V SoC on the DE10-Nano, step by step: VHDL, Nios II and Nios V, ARM HPS bare metal, Linux, Zephyr, secure boot, OTA and OPC UA.",
      logo: { src: "./src/logo.svg", alt: "cvsoc" },
      favicon: "/favicon.svg",
      customCss: ["./src/styles/bahonavi.css", "./src/styles/cvsoc.css", ...(workbench ? ["./src/styles/workbench.css"] : [])],
      social: [{ icon: "github", label: "GitHub", href: "https://github.com/bleviet/cvsoc" }],
      components: {
        // Light by default; the theme picker still offers Dark and Auto.
        ThemeProvider: "./src/components/ThemeProvider.astro",
        // Adds the Mermaid renderer (loaded only on pages with a diagram).
        Head: workbench ? "./src/components/HeadWorkbench.astro" : "./src/components/Head.astro",
        // Shows where a page sits in the learning path, above its title.
        PageTitle: "./src/components/PageTitle.astro",
      },
      expressiveCode: {
        shiki: {
          langs: extraLangs,
          // The docs use GitHub's names; Shiki calls these languages differently.
          langAlias: { sshconfig: "ssh-config", systemverilog: "system-verilog" },
        },
      },
      tableOfContents: { minHeadingLevel: 2, maxHeadingLevel: 3 },
      pagination: true,
      lastUpdated: false,
      sidebar: [
        {
          label: "Start",
          items: [{ label: "Learning path", link: "/" }],
        },
        ...sections.map((s) => ({
          label: s.label,
          // Only the tutorials are open; Starlight opens the group of the current page.
          collapsed: s.id !== "tutorials",
          items: sidebarFor(s),
        })),
      ],
    }),
  ],
});
