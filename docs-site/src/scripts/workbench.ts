// Step cards, progress bar and learning-path progress of the local workbench.
// Talks to workbench/server.py: asks for the state every few seconds, more
// often while a step is running. What a step runs is defined on the server.

type Status = "idle" | "running" | "ready" | "passed" | "stale" | "failed" | "stopped";
type Step = {
  id: string;
  kind: "setup" | "make" | "confirm" | "manual";
  title: string;
  note?: string;
  status: Status;
  reason?: string;
  blocked?: string;
  command?: string;
  question?: string;
  stage?: string;
  elapsed?: number;
  stopping?: boolean;
  last_duration?: number;
  finished?: number;
  has_log: boolean;
  errors?: string[];
  hint?: string;
  figures?: { label: string; value: string; bad: boolean }[];
  open_ended?: boolean;
  terminal?: boolean;
  try?: string[];
  link?: { url: string; label: string };
  inputs?: Input[];
  commands?: string[];
};
type Input = { name: string; label: string; example: string; value: string };
type Check = { id: string; label: string; state: "ok" | "todo" | "problem"; detail: string; fix?: string; command?: string; where?: string; link?: string };
type State = { checks: Check[]; pages: Record<string, { phase: string; checks: string[]; steps: Step[] }> };

const LABEL: Record<Status, string> = {
  idle: "Not done",
  running: "Running",
  ready: "Ready",
  passed: "Done",
  stale: "Out of date",
  failed: "Failed",
  stopped: "Stopped",
};
const MARK: Record<Status, string> = { idle: "", running: "", ready: "●", passed: "✓", stale: "↻", failed: "!", stopped: "■" };

const pageId = location.pathname.replace(/^\/|\/(index\.html)?$/g, "");

/** Build an element: el("p", { class: "x" }, "text", child). */
function el<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Record<string, string> = {}, ...children: (Node | string)[]) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...children);
  return node;
}

function duration(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

function ago(when: number) {
  const s = Date.now() / 1000 - when;
  if (s < 60) return "just now";
  if (s < 86400) return `${duration(s).replace(/ \d+ s$/, "")} ago`;
  return new Date(when * 1000).toLocaleDateString();
}

async function call(path: string, body?: object) {
  const response = await fetch(path, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error ?? "The workbench answered with an error.");
  return data;
}

function copyButton(text: string) {
  const button = el("button", { type: "button", class: "wb-link" }, "Copy");
  button.addEventListener("click", async () => {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
    setTimeout(() => (button.textContent = "Copy"), 1500);
  });
  return button;
}

const active = (step?: Step) => step?.status === "running" || step?.status === "ready";

/** One step on the page. A step may have several cards; they show the same state. */
class Card {
  id: string;
  shown = "";
  step?: Step;
  logRun: number | undefined;
  logNext = 0;
  logBusy = false;
  inputKey = "";

  title = el("strong", { class: "wb-title" });
  count = el("span", { class: "wb-count" });
  mark = el("span", { class: "wb-mark", "aria-hidden": "true" });
  status = el("span", { class: "wb-status", role: "status" });
  time = el("span", { class: "wb-time" });
  main = el("button", { type: "button", class: "wb-run" });
  second = el("button", { type: "button", class: "wb-second" });
  text = el("div", { class: "wb-text" });
  command = el("code");
  logText = el("pre", { tabindex: "0", "aria-label": "Output" });
  partial = el("span", { class: "wb-partial" });
  inputs = el("div", { class: "wb-inputs", hidden: "" });
  line = el("input", { type: "text", "aria-label": "Type a command", placeholder: "Type a command", autocomplete: "off", autocapitalize: "off", spellcheck: "false", maxlength: "500" });
  interrupt = el("button", { type: "button", class: "wb-second" }, "Ctrl+C");
  tries = el("div", { class: "wb-try" });
  terminal = el("div", { class: "wb-terminal", hidden: "" });
  history: string[] = [];
  historyAt = 0;
  log = el("details", { class: "wb-log" }, el("summary", {}, "Output"), this.logText, this.terminal);

  constructor(public root: HTMLElement, public bench: Bench) {
    this.id = root.dataset.step!;
    root.append(
      el("div", { class: "wb-head" },
        this.mark,
        el("div", { class: "wb-names" }, this.count, this.title, el("span", { class: "wb-line" }, this.status, this.time)),
        el("div", { class: "wb-buttons" }, this.second, this.main)),
      this.inputs,
      this.text,
      this.log,
    );
    this.logText.append(this.partial);
    const form = el("form", {}, this.line, el("button", { type: "submit", class: "wb-run" }, "Send"), this.interrupt);
    this.terminal.append(this.tries, form);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      this.type(this.line.value);
      this.line.value = "";
    });
    this.interrupt.addEventListener("click", () => this.bench.send("/api/interrupt", { page: pageId, step: this.id }));
    this.line.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      this.historyAt = Math.min(this.history.length, Math.max(0, this.historyAt + (e.key === "ArrowUp" ? -1 : 1)));
      this.line.value = this.history[this.historyAt] ?? "";
    });
    this.main.addEventListener("click", () => this.act(true));
    this.second.addEventListener("click", () => this.act(false));
    const file = `/api/log.txt?${new URLSearchParams({ page: pageId, step: this.id })}`;
    this.log.append(el("a", { class: "wb-file", href: file, target: "_blank" }, "Open the full log"));
    this.log.addEventListener("toggle", () => this.log.open && this.readLog());
  }

  /** Send a line to the program in the terminal. */
  type(text: string) {
    if (text.trim()) this.history.push(text);
    this.historyAt = this.history.length;
    this.logText.scrollTop = this.logText.scrollHeight;
    return this.bench.send("/api/send", { page: pageId, step: this.id, text });
  }

  /** Save the typed values that changed. */
  async saveInputs() {
    for (const field of this.inputs.querySelectorAll("input"))
      if (field.value.trim() !== field.dataset.saved)
        if (!(await this.bench.send("/api/input", { name: field.name, value: field.value }))) return field.focus(), false;
    return true;
  }

  async act(first: boolean) {
    const s = this.step;
    if (!s) return;
    const target = { page: pageId, step: s.id };
    if (s.kind === "setup") return this.bench.send("/api/check", {});
    if (s.kind === "confirm") return this.bench.send("/api/confirm", { ...target, yes: first });
    if (s.kind === "manual") return this.bench.send("/api/confirm", { ...target, yes: true });
    if (active(s)) return this.bench.send("/api/stop", target);
    if (!(await this.saveInputs())) return;
    this.log.open = true;
    return this.bench.send("/api/run", target);
  }

  show(step: Step, index: number, total: number, checks: Check[]) {
    this.step = step;
    const running = active(step);
    this.time.textContent = running
      ? `${duration(step.elapsed ?? 0)}${step.last_duration && !step.open_ended ? ` · last time ${duration(step.last_duration)}` : ""}`
      : step.finished ? ago(step.finished) : "";
    if (running && this.log.open) this.readLog();
    this.showInputs(step.inputs ?? [], running);

    // Rebuild the rest only when something changed, so that focus and selection stay.
    const key = JSON.stringify([{ ...step, elapsed: 0 }, step.kind === "setup" && checks]);
    if (key === this.shown) return;
    this.shown = key;

    this.root.dataset.status = step.status;
    this.count.textContent = `Task ${index + 1} of ${total}`;
    this.title.textContent = step.title;
    this.mark.textContent = MARK[step.status];
    const label = step.stopping ? "Stopping" : (step.status === "running" && (step.open_ended ? "Starting" : step.stage)) || LABEL[step.status];
    if (this.status.textContent !== label) this.status.textContent = label;

    // Buttons
    this.second.hidden = step.kind !== "confirm";
    this.second.textContent = "No";
    if (step.kind === "setup") this.main.textContent = "Check again";
    else if (step.kind === "confirm") this.main.textContent = "Yes";
    else if (step.kind === "manual") this.main.textContent = step.status === "passed" ? "Done again" : "Done";
    else if (running) this.main.textContent = "Stop";
    else if (step.open_ended) this.main.textContent = "Start";
    else this.main.textContent = step.status === "idle" ? "Run" : "Run again";
    const blocked = !running && step.blocked;
    // A missing value is no reason to disable the button: it saves what was typed.
    const typed = step.inputs?.some((i) => !i.value);
    this.main.disabled = this.second.disabled = (Boolean(blocked) && !typed) || Boolean(step.stopping);
    this.main.classList.toggle("wb-quiet", running || step.kind === "setup" || (["make", "manual"].includes(step.kind) && step.status === "passed"));

    // Text
    const lines: Node[] = [];
    if (step.question) lines.push(el("p", { class: "wb-question" }, step.question));
    if (step.kind === "setup") lines.push(this.setup(checks));
    if (step.reason && step.kind !== "setup") lines.push(el("p", {}, step.reason));
    if (blocked) lines.push(el("p", { class: "wb-blocked" }, step.blocked!));
    if (step.errors?.length) lines.push(el("pre", { class: "wb-errors" }, step.errors.join("\n")));
    if (step.hint) lines.push(el("p", { class: "wb-hint" }, step.hint));
    if (step.figures?.length) {
      const list = el("dl", { class: "wb-figures" });
      for (const f of step.figures) list.append(el("div", f.bad ? { class: "wb-bad" } : {}, el("dt", {}, f.label), el("dd", {}, f.value)));
      lines.push(list);
    }
    if (step.note && step.status === "idle") lines.push(el("p", {}, step.note));
    if (step.link && step.status === "ready")
      lines.push(el("p", {}, el("a", { href: step.link.url, target: "_blank", rel: "noopener" }, step.link.label)));
    for (const command of step.commands ?? [])
      lines.push(el("p", { class: "wb-command" }, el("code", {}, command), " ", copyButton(command)));
    if (step.command) {
      this.command.textContent = step.command;
      lines.push(el("p", { class: "wb-command" }, "Runs ", this.command, " ", copyButton(step.command)));
    }
    this.text.replaceChildren(...lines);

    const wasOpen = !this.terminal.hidden;
    this.terminal.hidden = !(step.terminal && running);
    if (!this.terminal.hidden && !wasOpen) {
      this.log.open = true;
      this.tries.replaceChildren(...(step.try ?? []).map((text) => {
        const chip = el("button", { type: "button", class: "wb-chip" }, text);
        chip.addEventListener("click", () => this.type(text));
        return chip;
      }));
    }
    this.line.disabled = step.status !== "ready";
    this.log.hidden = !step.has_log && !running;
    if (!running && this.log.open) this.readLog();
  }

  showInputs(inputs: Input[], running: boolean) {
    this.inputs.hidden = !inputs.length;
    const key = JSON.stringify([inputs, running]);
    if (key === this.inputKey) return;
    this.inputKey = key;
    const old = new Map([...this.inputs.querySelectorAll("input")].map((f) => [f.name, f]));
    for (const input of inputs) {
      let field = old.get(input.name);
      if (!field) {
        field = el("input", { type: "text", name: input.name, placeholder: input.example, autocomplete: "off", spellcheck: "false" });
        field.value = input.value;
        this.inputs.append(el("label", {}, input.label, field));
      } else if (field.value === field.dataset.saved) field.value = input.value; // changed in another card
      field.dataset.saved = input.value;
      field.disabled = running;
    }
  }

  setup(checks: Check[]) {
    const list = el("ul", { class: "wb-checks" });
    if (!checks.length) list.append(el("li", {}, "Checking…"));
    for (const c of checks) {
      const item = el("li", { "data-state": c.state },
        el("span", { class: "wb-mark", "aria-hidden": "true" }, c.state === "ok" ? "✓" : "!"),
        el("strong", {}, c.label), el("span", {}, c.detail));
      if (c.fix) {
        const fix = el("p", {}, c.fix);
        if (c.command) fix.append(" ", el("code", {}, c.command), " ", copyButton(c.command));
        if (c.link) fix.append(" ", el("a", { href: c.link }, "Open the guide"));
        item.append(fix);
      }
      list.append(item);
    }
    return list;
  }

  async readLog() {
    if (this.logBusy) return;
    this.logBusy = true;
    try {
      const query = (from: number) => call(`/api/log?${new URLSearchParams({ page: pageId, step: this.id, from: String(from) })}`);
      let data = await query(this.logNext);
      if (data.run !== this.logRun) {
        // Another run: start again from its first line.
        if (this.logNext) data = await query(0);
        this.logRun = data.run;
        this.logText.replaceChildren(data.from ? "(The beginning is only in the log file.)\n" : "", this.partial);
      }
      const pre = this.logText;
      const atEnd = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
      if (data.lines.length) this.partial.before(data.lines.join("\n") + "\n");
      this.partial.textContent = data.partial;
      this.logNext = data.next;
      if (atEnd) pre.scrollTop = pre.scrollHeight;
    } catch {
      // The next state request reports a lost connection.
    } finally {
      this.logBusy = false;
    }
  }
}

class Bench {
  cards: Card[];
  bar?: HTMLElement;
  barKey = "";
  message = el("div", { class: "wb-message", role: "alert", hidden: "" });
  timer = 0;
  asking = false;

  constructor() {
    this.cards = [...document.querySelectorAll<HTMLElement>(".wb-step")].map((root) => new Card(root, this));
    const seen = new Set<string>();
    for (const card of this.cards) {
      if (!seen.has(card.id)) card.root.id = `run-${card.id}`;
      seen.add(card.id);
    }
    document.body.append(this.message);
    if (this.cards.length) {
      this.bar = el("nav", { class: "wb-bar not-content", "aria-label": "Tutorial progress" });
      document.querySelector("main")?.append(this.bar);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) this.send("/api/check", {});
      });
    }
    this.poll();
  }

  say(text: string) {
    this.message.textContent = text;
    this.message.hidden = !text;
  }

  /** Returns whether the workbench accepted the request. */
  async send(path: string, body: object) {
    try {
      this.show(await call(path, body));
      this.say("");
    } catch (e) {
      this.say(e instanceof TypeError ? "The workbench is not running. Start it with: make -C workbench" : (e as Error).message);
      return false;
    }
    this.poll();
    return true;
  }

  async poll() {
    clearTimeout(this.timer);
    if (this.asking) return;
    this.asking = true;
    let wait = 5000;
    try {
      const state: State = await call("/api/state");
      this.show(state);
      if (this.lost) this.say("");
      this.lost = false;
      const steps = Object.values(state.pages).flatMap((p) => p.steps);
      if (steps.some(active) || !state.checks.length) wait = 700;
    } catch (e) {
      this.lost = true;
      this.say(e instanceof TypeError ? "The workbench is not running. Start it with: make -C workbench" : (e as Error).message);
    }
    this.asking = false;
    this.timer = window.setTimeout(() => this.poll(), wait);
  }
  lost = false;

  show(state: State) {
    const page = state.pages[pageId];
    const steps = page?.steps ?? [];
    const checks = state.checks.filter((c) => page?.checks.includes(c.id)).sort((a, b) => page.checks.indexOf(a.id) - page.checks.indexOf(b.id));
    for (const card of this.cards) {
      const i = steps.findIndex((s) => s.id === card.id);
      if (i >= 0) card.show(steps[i], i, steps.length, checks);
    }
    if (this.bar) this.showBar(steps);
    this.showPath(state);
  }

  /** The bar at the bottom: one dot per step, and the step to do next. */
  showBar(steps: Step[]) {
    const now = steps.find((s) => s.status === "running") ?? steps.find((s) => s.status !== "passed" && s.status !== "ready");
    const done = steps.filter((s) => s.status === "passed" || s.status === "ready").length;
    let text = "All tasks done";
    if (now?.status === "running") text = `${now.title}: ${now.stage ?? "running"}, ${duration(now.elapsed ?? 0)}`;
    else if (now) text = `Next: ${now.title}`;
    else if (steps.some((s) => s.status === "ready")) text = "All tasks done. A program is still running.";
    const key = JSON.stringify([text, steps.map((s) => s.status)]);
    if (key === this.barKey) return;
    // Do not replace the links under the keyboard focus only because time passed.
    const status = this.bar!.querySelector(".wb-bar-text");
    const dots = JSON.stringify([now?.id, steps.map((s) => s.status)]);
    this.barKey = key;
    if (status && this.bar!.dataset.dots === dots) {
      status.textContent = text;
      return;
    }
    this.bar!.dataset.dots = dots;
    const list = el("ol", { class: steps.length > 12 ? "wb-dots wb-small" : "wb-dots" });
    steps.forEach((s, i) => {
      const name = `Task ${i + 1}: ${s.title} (${LABEL[s.status]})`;
      list.append(el("li", {}, el("a", { href: `#run-${s.id}`, "data-status": s.status, title: name, "aria-label": name }, MARK[s.status] || String(i + 1))));
    });
    this.bar!.replaceChildren(list, el("span", { class: "wb-bar-text" }, text), el("span", { class: "wb-bar-count" }, `${done} of ${steps.length}`));
    if (now) this.bar!.append(el("a", { class: "wb-bar-go", href: `#run-${now.id}` }, "Go to task"));
  }

  /** The learning path on the landing page: steps done per phase. */
  showPath(state: State) {
    const phases = new Map<string, { done: number; total: number }>();
    for (const page of Object.values(state.pages)) {
      const p = phases.get(page.phase) ?? { done: 0, total: 0 };
      p.done += page.steps.filter((s) => s.status === "passed" || s.status === "ready").length;
      p.total += page.steps.length;
      phases.set(page.phase, p);
    }
    for (const [phase, { done, total }] of phases) {
      const tab = document.getElementById(`tab-${phase}`);
      if (!tab) continue;
      let badge = tab.querySelector(".wb-path");
      if (!badge) tab.append((badge = el("span", { class: "wb-path" })));
      badge.textContent = done === total ? "✓" : `${done}/${total}`;
      badge.setAttribute("aria-label", `${done} of ${total} tasks done`);
      badge.toggleAttribute("data-done", done === total);
    }
  }
}

export function startWorkbench() {
  if (document.querySelector(".wb-step, [data-lp]")) new Bench();
}
