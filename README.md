![Photo of printed example of XKCD #1783](./photo.jpg)

# pxkcd

Print xkcd comics on a USB ESC/POS thermal printer.

## Install

From this directory, with Python 3.10 or later:

```sh
python -m pip install .
```

Your user needs permission to write to the printer device (usually by joining
the `lp` group and logging in again).

## Usage

```sh
pxkcd                     # print the latest comic
pxkcd 3337                # print a specific comic
pxkcd --paper-width 58    # use 58 mm paper
pxkcd --upright           # print without rotating 180 degrees
pxkcd --no-cut            # disable automatic paper cutting
pxkcd --help              # see all options
```

Defaults: 80 mm paper, 180 dpi, `/dev/usb/lp0`, and a full cut after each
comic. Use `--device` to select another printer, or `--no-cut` if it does not
support cutting. Comics that cannot be printed are replaced with a QR code.

## Automatically print new comics

```sh
pxkcd --watch --verbose
```

The watcher checks hourly. On its first check it records the latest comic
without printing; it then prints new comics in order. Keep it running, or set
it up with your service manager. Use `--interval` to change the check interval.

If printing fails or is interrupted, check the printer and state file before
restarting to avoid partial or duplicate prints. Progress is stored in
`~/.local/state/pxkcd/last-issue` by default; use `--state-file` to change it.

## Development

```sh
python -m pip install -e '.[dev]'
make check
```

## Nix

From this directory:

```sh
nix profile install path:$PWD  # install
nix build path:.               # build without installing
nix develop path:.             # development shell
```

Without flakes, use `nix-build` or `nix-shell`.

### NixOS service

Add this repository as an input to your system flake (using its actual path):

```nix
inputs.pxkcd.url = "path:/absolute/path/to/pxkcd";
```

Add the module and configuration to your system's `modules` list, with
`inputs` bound in your flake's `outputs`:

```nix
inputs.pxkcd.nixosModules.default
{
  services.pxkcd = {
    enable = true;
    # Optional: device, printerGroup, interval, and extraArgs
    # extraArgs = [ "--paper-width" "58" ];
  };
}
```

Rebuild with `sudo nixos-rebuild switch --flake /path/to/system-flake#your-host`.
Ensure the printer group (default `lp`) can write to the device. Check the
service with `systemctl status pxkcd` or `journalctl -u pxkcd`. Its state is
stored separately in `/var/lib/pxkcd/last-issue`.
