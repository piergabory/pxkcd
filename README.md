# pxkcd

Print xkcd comics on a USB ESC/POS thermal printer.

## Install

Python 3.10+:

```sh
python -m pip install .
```

Or with Nix:

```sh
nix-build
./result/bin/pxkcd --help
```

Your user needs access to the printer device. If newly added to the `lp` group,
start a new login or use `sg lp -c 'pxkcd 3337'`.

## Usage

```sh
pxkcd                            # latest comic
pxkcd 3337                       # a specific comic
pxkcd 3334 --max-scale 1.2 --min-scale 0.5
pxkcd 3335 --paper-width 58 --no-text
pxkcd --help                     # all options
```

Images are enlarged up to 1.2×, rotated if useful, and reduced to fit. The
centered receipt has 1.5 cm of top padding, followed by the comic, number,
bold title and italic alt text. It is rotated 180° for an upside-down printer;
use `--upright` to disable this.

Defaults are 80 mm paper, 180 dpi and `/dev/usb/lp0`. The estimated printable
width subtracts 8 mm for margins and rounds to 8-dot increments (512 dots by
default). Use `--dpi`, `--printable-dots` or `--device` to override these.

Unprintable comics use a labeled QR code linking to the issue, or the xkcd home
page if latest-issue metadata is unavailable. With `--no-text`, they return an
error instead. Printer failures are errors and partial jobs are not retried.
Each `pxkcd` job takes a nonblocking advisory lock on the printer device before
writing; a concurrent job using the same device fails without sending data.
Other software must honor the same lock, and different device nodes for the same
physical printer are not coordinated.

## Automatically print new comics

Run the watcher on a computer that stays on and has access to the printer:

```sh
pxkcd --watch --verbose
pxkcd --watch --interval 1800 --device /dev/usb/lp0
```

On its first successful check, the watcher records the latest issue without
printing it; later issues are printed in order, including those published while
the watcher was stopped. It checks every hour by default. Keep the command
running, or configure your service manager to start it on login or boot. Stop
it with Ctrl+C. Usual printer and layout options apply in watch mode, but a
specific issue number cannot be selected.

Progress is stored in `$XDG_STATE_HOME/pxkcd/last-issue`, or
`~/.local/state/pxkcd/last-issue` when `XDG_STATE_HOME` is unset. Use
`--state-file PATH` for a different watcher or printer. Only one watcher can
use a given state file at a time. A network or metadata failure is retried at
the next check; an unprintable image uses the usual QR fallback. A printer or
state-file error stops the watcher. Progress is saved after each successful
print; if printing or saving progress fails, or the process is interrupted
between printing and saving, check the printer and state file before restarting
to avoid printing a partial or duplicate job. An automatically restarted service
should not blindly restart after such failures.
Use the same state file for watchers targeting the same printer: separate state
files track progress independently and can print the same issue sequentially.

## Development

Install tools with `python -m pip install -e '.[dev]'` or enter `nix-shell`.

```sh
make check   # lint, format check, type check and tests
make format  # apply formatting
```
