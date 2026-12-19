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

## Development

Install tools with `python -m pip install -e '.[dev]'` or enter `nix-shell`.

```sh
make check   # lint, format check, type check and tests
make format  # apply formatting
```
