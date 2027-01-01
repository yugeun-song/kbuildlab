# kbuildlab

A command-line tool that builds a Linux kernel in a container, boots it
in QEMU and debugs it with gdb or drgn. It targets arm64, riscv64 and
x86_64.

- `README.md` is the entry point and quickstart. Its "Layout" section names
  the file under `lib/` that holds each command. Topic manuals live in `docs/`:
  `docs/trees-and-config.md` (including "The tree.conf" grammar and the readers
  that must parse it alike, and "The lab/ record"), `docs/indexing.md`,
  `docs/run-and-debug.md` (including "The run state"), and
  `docs/presets-and-containers.md`.
- Format with `shfmt -w .` and `ruff format .`; `.editorconfig`,
  `ruff.toml` and `ty.toml` hold the settings. `python3 -B tests/style.py`
  fails while a formatter would change a file, an installed `shellcheck` or `ty`
  reports a problem, or a tracked file holds a non-Latin letter.
- Each file in `tests/` is a standalone script, and no runner exists. Run
  one as `python3 -B tests/NAME.py`. `guest.py`, `gdb-guest.py`, `drgn-guest.py`,
  `dt-guest.py`, `subsystems-guest.py` and `run-refusals.py` take a registered tree
  and start QEMU. `run-devices.py` takes one of x86_64 and starts no guest, like the
  others. After a change to `presets/soft`, to the trim or to the devices of a plain
  run, run `subsystems-guest.py` on a tree of each architecture: a symbol that is on
  is not yet a subsystem that works.
- `lib/cli.py` describes every command's options for `--help` and Tab
  completion. When you add or change an option, change `lib/cli.py` too:
  `tests/cli.py` fails while it and the parsing code disagree.
- kbuildlab itself writes `lab/`. `config` and `update` record each tree
  under `lab/trees/`, and `lab/workspace/` keeps the workspace's own files
  (`docs/trees-and-config.md`, "The lab/ record"). `ruff.toml` and `.editorconfig` leave
  `lab/` out.
- Other repositories read this one's output. The nvim-config debugger
  starts gdb from `kbuildlab attach --json`, and `attach` hands gdbtools
  its `GDBTOOLS_*` settings (`lib/run-gdb.sh`). The run state's `KBL_*`
  keys are added, never renamed (`docs/run-and-debug.md`, "The run state").
