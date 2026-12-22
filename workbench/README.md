# Workbench

The documentation with a **Run** button at each command. Click through a
tutorial: build, connect the board, program it. Each task shows what it is doing,
its output, and whether it worked. Your progress is kept.

```bash
make -C workbench
```

This builds the site if needed, starts the workbench and opens
<http://localhost:8420>. Use the link printed in the terminal: it carries the
key that lets your browser run tasks. Ctrl+C stops the workbench and what it is running.

**You need** `make`, Python 3.9 or newer, and Docker. Quartus and Node.js 22.12
are used from your computer if they are there, otherwise from Docker.

**Ready:** the tutorials of Phases 0 to 11 and "Program the board from WSL2". What
else a phase needs (Quartus 23.1 for Nios II, the RISC-V compiler for Nios V,
OpenOCD, the Zephyr SDK, …) is shown by "Check your setup" on its page.

## What you do yourself

- **Writing an SD card.** It erases a disk, so the card only shows the command to copy.
- **Commands with `sudo`,** and everything you type on the board itself.
- **Looking at the LEDs and pressing the buttons.** The card asks what you see.

## What the states mean

- **Done:** it worked, also when you ran the command yourself in a terminal.
- **Ready:** a server or a terminal that runs until you press Stop. Other tasks can use it meanwhile.
- **Out of date:** a source file changed since. The card names the file.
- **Failed:** the card shows the errors of the tool and, for known problems, what to do.

## How it works

- `server.py` (Python standard library) serves the site and runs the tasks. A
  task is always `make -C <dir> <target>`, the command the card shows.
- `steps/*.json` defines the tasks of a tutorial. `<!-- run: id -->` in its
  Markdown says where the card goes.
- `../docs-site` builds the pages; see its README.
- `.state/` holds the progress and the last log of each task. Delete it to start over.

It listens on this computer only (`127.0.0.1`). The browser sends the name of a
task, never a command, and needs the key from the terminal. Values you type, such
as the address of the board, are checked before `make` gets them. A terminal task
passes what you type to its program, for example GDB.

## Add a tutorial

1. Write `steps/<tutorial>.json`, with Phase 0 as the example:
   - `dir`, `target`: what to run. `needs`: earlier tasks. `locks`: tasks that share one never run together (`jtag`, the project).
   - `sources`, `outputs`: files that decide between Done and Out of date.
   - `expect`: text that must appear in the output. `hints`: advice for known errors.
   - `done_when`: a setup check that decides instead of the last run.
   - `service`: runs until it is stopped; `ready` is the text that shows that it is up. `link`: a page to open then.
   - `terminal`: like a service, with a line to type into; `try` lists examples.
   - `args`: variables for `make`, such as `{"HOST": "{board}"}`. `{board}` and `{pattern}` are fields on the card (`INPUTS` in `server.py`).
   - `kind`: `confirm` asks the reader a `question`; `manual` shows `commands` to copy.
   - For the whole page, `checks`: what "Check your setup" looks at (the methods of `Checks` in `server.py`).
   - `usb`: pass the bus ID of the USB-Blaster to `make`.
2. Put `<!-- run: id -->` on its own line under the command in the Markdown.
3. `make -C workbench test site`

The target must fail when its tool fails: no `|| true` at the end of a recipe.
