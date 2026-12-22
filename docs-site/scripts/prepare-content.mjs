// Copy the repo's Markdown into the Starlight content folder, so docs/ and
// <project>/doc/ stay the only source and still read well on GitHub.
//
// Per page (see ../pages.mjs for which file goes where):
// - the first "# Heading" becomes the frontmatter title (Starlight prints it);
// - ```mermaid fences become <pre class="mermaid"> (rendered in the browser);
// - relative links to other pages become site links, links to other repo
//   files or to Markdown that is not on the site go to GitHub;
// - "Edit page" points at the source file on GitHub.
//
// - "<!-- run: step -->" marks the place of a workbench step
//   (../../workbench/steps): a step card with WORKBENCH=1, otherwise removed.
//
// The build stops on a link to a file that does not exist, and on a Markdown
// file in docs/ or <project>/doc/ that pages.mjs neither lists nor excludes,
// and on a step marker without a step (or the other way round).

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { pages, excluded, repoUrl, repoBranch, pageUrl } from "../pages.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const site = path.resolve(here, "..");
const repo = path.resolve(site, "..");
const out = path.join(site, "src", "content", "docs");
const workbench = process.env.WORKBENCH === "1";
const base = (process.env.DOCS_BASE ?? (workbench ? "/" : "/cvsoc")).replace(/\/$/, "");

const rel = (abs) => path.relative(repo, abs).split(path.sep).join("/");
const problems = [];

// 1. Every Markdown file under docs/ and <project>/doc/ must be accounted for.
function walk(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name);
    return e.isDirectory() ? walk(p) : [p];
  });
}
const docDirs = [path.join(repo, "docs")];
for (const e of fs.readdirSync(repo, { withFileTypes: true })) {
  const d = path.join(repo, e.name, "doc");
  if (e.isDirectory() && /^\d/.test(e.name) && fs.existsSync(d)) docDirs.push(d);
}
const listed = new Map(pages.map((p) => [p.src, p]));
const isExcluded = (r) => excluded.some((x) => (x.endsWith("/") ? r.startsWith(x) : r === x));
for (const dir of docDirs) {
  for (const f of walk(dir)) {
    if (!f.endsWith(".md")) continue;
    const r = rel(f);
    if (!listed.has(r) && !isExcluded(r)) {
      problems.push(`${r}: not in docs-site/pages.mjs (add it to \`pages\` or \`excluded\`)`);
    }
  }
}
for (const p of pages) {
  if (!fs.existsSync(path.join(repo, p.src))) problems.push(`pages.mjs: ${p.src} does not exist`);
}

// 2. Turn each listed file into a Starlight page.
const escapeHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const githubUrl = (r, isDir) => `${repoUrl}/${isDir ? "tree" : "blob"}/${repoBranch}/${r}`;

function rewriteLink(file, target) {
  if (/^[a-z][a-z0-9+.-]*:/i.test(target) || target.startsWith("#") || target.startsWith("/")) return target;
  const [p, frag] = target.split("#");
  const abs = path.resolve(path.dirname(file), decodeURIComponent(p));
  const r = rel(abs);
  const hash = frag ? `#${frag}` : "";
  const page = listed.get(r);
  if (page) return base + pageUrl(page) + hash;
  if (!fs.existsSync(abs)) {
    problems.push(`${rel(file)}: link to missing file ${target}`);
    return target;
  }
  return githubUrl(r, fs.statSync(abs).isDirectory()) + hash;
}

// Workbench steps per page: { "docs/….md": Set of step ids }.
const stepsDir = path.join(repo, "workbench", "steps");
const steps = new Map();
for (const f of fs.readdirSync(stepsDir).filter((f) => f.endsWith(".json"))) {
  const page = JSON.parse(fs.readFileSync(path.join(stepsDir, f), "utf8"));
  const listedPage = listed.get(page.source);
  if (!listedPage || `${listedPage.section}/${listedPage.slug}` !== page.page || listedPage.phase !== page.phase) {
    problems.push(`workbench/steps/${f}: page, source or phase does not match pages.mjs`);
  }
  steps.set(page.source, new Set(page.steps.map((s) => s.id)));
}

function placeSteps(file, text) {
  const known = steps.get(rel(file)) ?? new Set();
  const placed = new Set();
  const result = text.replace(/^<!--\s*run:\s*([\w-]+)\s*-->$/gm, (all, id) => {
    if (!known.has(id)) problems.push(`${rel(file)}: "run: ${id}" has no step in workbench/steps/`);
    placed.add(id);
    return workbench ? `<div class="wb-step not-content" data-step="${id}"></div>` : "";
  });
  for (const id of known) {
    if (!placed.has(id)) problems.push(`${rel(file)}: step "${id}" of workbench/steps/ has no "<!-- run: ${id} -->"`);
  }
  return result;
}

// Rewrite links outside code: skip fenced blocks and inline code spans.
function rewriteProse(file, text) {
  const codeSpans = [];
  let t = text.replace(/(`+)[^`\n][\s\S]*?\1/g, (m) => `\u0000${codeSpans.push(m) - 1}\u0000`);
  t = t.replace(/(!?)\[([^\]]*(?:\[[^\]]*\][^\]]*)*)\]\(\s*<?([^)\s>]+)>?(\s+"[^"]*")?\s*\)/g,
    (all, bang, label, target, title = "") => `${bang}[${label}](${rewriteLink(file, target)}${title})`);
  t = t.replace(/^(\s{0,3}\[[^\]]+\]:\s*)(\S+)/gm, (all, lead, target) => lead + rewriteLink(file, target));
  t = t.replace(/(<a\s[^>]*href=")([^"]+)(")/g, (all, a, target, b) => a + rewriteLink(file, target) + b);
  return t.replace(/\u0000(\d+)\u0000/g, (m, i) => codeSpans[+i]);
}

function convert(file, text) {
  const lines = text.split("\n");
  const result = [];
  let prose = [];
  const flush = () => {
    if (prose.length) result.push(rewriteProse(file, prose.join("\n")));
    prose = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const open = lines[i].match(/^(\s*)(`{3,}|~{3,})\s*([\w+-]*)/);
    if (!open) {
      prose.push(lines[i]);
      continue;
    }
    flush();
    const [, indent, fence, lang] = open;
    const body = [];
    let j = i + 1;
    while (j < lines.length && !lines[j].trimStart().startsWith(fence)) body.push(lines[j++]);
    if (lang === "mermaid") {
      const src = body.map((l) => (l.startsWith(indent) ? l.slice(indent.length) : l)).join("\n");
      result.push(`${indent}<pre class="mermaid not-content">${escapeHtml(src)}</pre>`);
    } else {
      result.push(lines.slice(i, j + 1).join("\n"));
    }
    i = j;
  }
  flush();
  return result.join("\n");
}

// Page titles: drop the Diátaxis prefix (the sidebar already says it) and Markdown.
function cleanTitle(t) {
  return t
    .replace(/^(Explanation|How-to|Tutorial)\s*[:—–-]\s*/i, "")
    .replace(/`/g, "")
    .replace(/\*\*/g, "")
    .trim();
}

fs.rmSync(out, { recursive: true, force: true });
fs.mkdirSync(out, { recursive: true });

for (const page of pages) {
  const file = path.join(repo, page.src);
  if (!fs.existsSync(file)) continue;
  let text = fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n");
  const m = text.match(/^#\s+(.+?)\s*$/m);
  const title = cleanTitle(m ? m[1] : page.label);
  if (m) text = text.replace(m[0], "").replace(/^\s*\n/, "");

  const fm = [
    "---",
    `title: ${JSON.stringify(title)}`,
    `sidebar:\n  label: ${JSON.stringify(page.label)}`,
    `editUrl: ${JSON.stringify(`${repoUrl}/edit/${repoBranch}/${page.src}`)}`,
    "---",
    "",
  ].join("\n");
  const dest = path.join(out, page.section, `${page.slug}.md`);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.writeFileSync(dest, fm + "\n" + convert(file, placeSteps(file, text)));
}

// 3. The landing page is written for the site (it is generated from pages.mjs).
const landing = fs.readFileSync(path.join(site, "src", "landing", "index.mdx"), "utf8");
fs.writeFileSync(path.join(out, "index.mdx"), landing.replaceAll("{{BASE}}", base));

if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
console.log(`prepared ${pages.length} pages`);
