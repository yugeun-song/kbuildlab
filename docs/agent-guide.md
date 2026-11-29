# kbuildlab

A command-line tool that builds a Linux kernel in a container, boots it
in QEMU and debugs it with gdb or drgn. It targets arm64, riscv64 and
x86_64.

- `README.md` is the manual. Its "Layout" section names the file under
  `lib/` that holds each command. "The tree.conf" gives the grammar of a
  tree's settings and names the readers that must parse it alike.
- Format with `shfmt -w .` and `ruff format .`; `.editorconfig`,
  `ruff.toml` and `ty.toml` hold the settings. `python3 -B tests/style.py`
  fails while a formatter would change a file, an installed `ty` reports a
  problem, or a tracked file holds a non-Latin letter.
- Each file in `tests/` is a standalone script, and no runner exists. Run
  one as `python3 -B tests/NAME.py`. `guest.py`, `dt-guest.py` and
  `run-refusals.py` take a registered tree and start QEMU; the others
  start no guest.
- `lib/cli.py` describes every command's options for `--help` and Tab
  completion. When you add or change an option, change `lib/cli.py` too:
  `tests/cli.py` fails while it and the parsing code disagree.
- kbuildlab itself writes `lab/`. `config` and `update` record each tree
  under `lab/trees/`, and `lab/workspace/` keeps the workspace's own files
  (`README.md`, "The lab/ record"). `ruff.toml` and `.editorconfig` leave
  `lab/` out.
- Other repositories read this one's output. The nvim-config debugger
  starts gdb from `kbuildlab attach --json`, and `attach` hands gdbtools
  its `GDBTOOLS_*` settings (`lib/run-gdb.sh`). The run state's `KBL_*`
  keys are added, never renamed (`README.md`, "The run state").
