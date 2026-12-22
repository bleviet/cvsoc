# Documentation site

The Markdown in `docs/` and `<project>/doc/`, published as a website with
search, a learning-path overview, light and dark mode (light by default) and
rendered Mermaid diagrams, in the bahonavi look. Built with Starlight (Astro).

Published at <https://bleviet.github.io/cvsoc/> by `.github/workflows/docs.yml`
on every push to `master` that touches the docs. One-time setup on GitHub:
Settings → Pages → Source: **GitHub Actions**.

## How it works

- **Source:** the Markdown in `docs/` and `<project>/doc/`. Nothing is written
  for the site only, except the landing page (`src/landing/index.mdx`); the
  files read the same on GitHub.
- **Page list:** `pages.mjs` puts every file into one of the four Diátaxis
  sections (tutorials, how-to guides, explanation, reference), gives it a
  short sidebar label, a URL, and the phase it belongs to. The sidebar and the
  landing page's learning path are built from this list, and so is the bar
  above the title of every page that belongs to a phase
  (`src/components/PageTitle.astro`), which links back to its place in the
  path. Each phase has a track and a one-line summary there.
- **Preparation:** `scripts/prepare-content.mjs` copies the Markdown into
  `src/content/docs/`, takes each page title from its first heading, turns
  links to other pages into site links and links to source files into GitHub
  links, and turns ```` ```mermaid ```` fences into diagrams.
- **The build stops** on a link to a file that does not exist, and on a
  Markdown file in `docs/` or `<project>/doc/` that `pages.mjs` neither lists
  nor excludes.

## Add a page

1. Write the Markdown in `docs/` (Diátaxis names: `tutorial_*`, `howto_*`,
   `explanation_*`) or in `<project>/doc/`.
2. Add one line to `pages` in `pages.mjs`: section, group, slug, label, phase.
   Order in the list is order in the sidebar.
3. `npm run build`.

## Workbench steps

`<!-- run: build -->` on its own line in a page marks a step of the local
[workbench](../workbench/README.md). The public site drops these comments. With
`WORKBENCH=1` the build writes to `../workbench/.site` and puts a card with a Run
button there (`src/scripts/workbench.ts`, `src/styles/workbench.css`). Both
builds stop when a marker and `workbench/steps/*.json` do not match.

## Code highlighting

Shiki colours the code blocks. For languages it does not ship, the site has
its own TextMate grammars in `src/grammars/` (`dts`, `gdb`, `kconfig`,
`armasm`, `ld`, `u-boot`),
registered in `astro.config.mjs`. To add one, drop a `<lang>.tmLanguage.json`
there and add its name to `extraLangs`. Use scopes the Night Owl themes colour
(`keyword`, `string`, `constant.numeric`, `entity.name.tag`, `variable`, …),
and check both themes: some scopes, such as `entity.name.class`, are black in
the light theme.
Astro caches rendered pages in `.astro/`: delete it to see grammar changes.

## Edit locally

Needs Node.js 22.12 or newer.

```bash
cd docs-site
npm install          # once
npm run dev          # live preview on http://localhost:4321/cvsoc/
npm run build        # what CI does; fails on broken links
```

For a host other than GitHub Pages, set `DOCS_SITE` and `DOCS_BASE`
(for example `DOCS_SITE=https://docs.example.com DOCS_BASE=/ npm run build`).

## Look

`src/styles/bahonavi.css` (colours, fonts: same tokens as bahonavi.com) and
`src/styles/cvsoc.css` (learning path, phase bar, section colours, diagrams).
Logo `src/logo.svg`, tab icon `public/favicon.svg`. Fonts are served from the
site (`public/fonts/`, SIL Open Font License).
