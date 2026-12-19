"""Print an xkcd comic as an ESC/POS raster receipt."""

from __future__ import annotations

import argparse
import fcntl
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import qrcode
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

MAX_DOWNLOAD = 20 * 1024 * 1024
MAX_HEIGHT = 32_000
Image.MAX_IMAGE_PIXELS = 40_000_000
Font = ImageFont.ImageFont | ImageFont.FreeTypeFont


@dataclass
class Comic:
    number: int | None
    title: str = ""
    alt: str = ""
    image_url: str = ""

    @property
    def url(self) -> str:
        if self.number is None:
            return "https://xkcd.com/"
        return f"https://xkcd.com/{self.number}/"


def positive_float(value: str) -> float:
    try:
        result = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive number") from exc
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return result


def positive_int(value: str) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if result <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return result


def add_issue_options(result: argparse.ArgumentParser) -> None:
    issues = result.add_mutually_exclusive_group()
    issues.add_argument(
        "issue",
        nargs="?",
        type=positive_int,
        help="comic number (default: latest)",
    )
    issues.add_argument(
        "-n",
        "--number",
        type=positive_int,
        help="comic number (alternative to ISSUE)",
    )


def add_scale_options(result: argparse.ArgumentParser) -> None:
    result.add_argument(
        "--max-scale",
        type=positive_float,
        default=1.2,
        metavar="FACTOR",
        help="maximum image scale (default: 1.2)",
    )
    result.add_argument(
        "--min-scale",
        type=positive_float,
        default=None,
        metavar="FACTOR",
        help="minimum acceptable image scale (default: no minimum)",
    )


def add_paper_options(result: argparse.ArgumentParser) -> None:
    result.add_argument(
        "-w",
        "--paper-width",
        type=positive_float,
        default=80.0,
        metavar="MM",
        help="paper width in mm (default: 80; assumes 8 mm unprintable)",
    )
    result.add_argument(
        "--printable-dots",
        type=positive_int,
        metavar="DOTS",
        help="override the calculated printable width in dots",
    )


def add_device_options(result: argparse.ArgumentParser) -> None:
    result.add_argument(
        "--dpi",
        type=positive_int,
        default=180,
        help="printer resolution (default: 180 dpi)",
    )
    result.add_argument(
        "-d",
        "--device",
        default="/dev/usb/lp0",
        help="ESC/POS device (default: /dev/usb/lp0)",
    )
    result.add_argument(
        "--cut",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="cut paper after each comic (default: enabled)",
    )


def add_layout_options(result: argparse.ArgumentParser) -> None:
    result.add_argument(
        "--no-text",
        action="store_true",
        help="print only the image; fail instead of an unlabeled QR code",
    )
    result.add_argument(
        "--upright",
        action="store_true",
        help="do not rotate the complete receipt 180 degrees",
    )
    result.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show rendering and printing details",
    )


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="pxkcd",
        description=(
            "Print an xkcd comic on an ESC/POS thermal printer. "
            "Defaults to the latest comic."
        ),
        epilog="Unprintable images use a QR code unless --no-text is set.",
    )
    add_issue_options(result)
    add_scale_options(result)
    add_paper_options(result)
    add_device_options(result)
    add_layout_options(result)
    result.add_argument(
        "--watch", action="store_true", help="print new comics as they appear"
    )
    result.add_argument(
        "--interval",
        type=positive_float,
        metavar="SECONDS",
        default=None,
        help="watch polling interval in seconds (default: 3600)",
    )
    result.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="watch progress file (default: $XDG_STATE_HOME/pxkcd/last-issue)",
    )
    return result


def printable_width(paper_width: float, dpi: int, override: int | None) -> int:
    if override is not None:
        dots = override
        if dots % 8:
            raise ValueError("--printable-dots must be a multiple of 8")
    else:
        if paper_width <= 8:
            raise ValueError("paper width must exceed the 8 mm margins")
        dots = round((paper_width - 8) * dpi / 25.4 / 8) * 8
    if dots < 64 or dots > 2048:
        raise ValueError("printable width must be between 64 and 2048 dots")
    return dots


def download(url: str) -> bytes:
    headers = {"User-Agent": "pxkcd/0.1 (thermal comic printer)"}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        data: bytes = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("download exceeds the 20 MiB limit")
    return data


def fetch_comic(number: int | None) -> Comic:
    path = f"{number}/" if number is not None else ""
    url = f"https://xkcd.com/{path}info.0.json"
    data = json.loads(download(url))
    actual_number = data["num"]
    invalid = not isinstance(actual_number, int) or actual_number <= 0
    if invalid or (number is not None and actual_number != number):
        raise ValueError("xkcd returned an invalid comic number")
    return Comic(actual_number, data["safe_title"], data["alt"], data["img"])


def load_image(url: str) -> Image.Image:
    if not url.startswith("https://"):
        raise ValueError("comic image URL is not HTTPS")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(download(url))) as source:
            source.seek(0)
            source.load()
            # Flatten transparent pixels onto white.
            rgba = source.convert("RGBA")
            background = Image.new("RGBA", rgba.size, "white")
            return Image.alpha_composite(background, rgba).convert("RGB")


def resize_image(image: Image.Image, width: int, scale: float) -> Image.Image:
    new_width = min(width, max(1, round(image.width * scale)))
    new_height = max(1, round(image.height * scale))
    if new_height > MAX_HEIGHT:
        raise ValueError(f"scaled image exceeds {MAX_HEIGHT} dots in height")
    if image.size == (new_width, new_height):
        return image
    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def fit_image(
    image: Image.Image, width: int, maximum: float, minimum: float | None
) -> tuple[Image.Image, float, bool]:
    if image.width <= 0 or image.height <= 0:
        raise ValueError("image has no dimensions")
    scale = min(maximum, width / image.width)
    rotated_scale = min(maximum, width / image.height)
    rotated = rotated_scale > scale
    if rotated:
        image = image.transpose(Image.Transpose.ROTATE_90)
        scale = rotated_scale
    if minimum is not None and scale + 1e-12 < minimum:
        raise ValueError(
            f"image needs scale {scale:.3f}, below minimum {minimum:g}"
        )
    return resize_image(image, width, scale), scale, rotated


def draw_qr(matrix: list[list[bool]], module: int) -> Image.Image:
    size = len(matrix) * module
    result = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(result)
    for y, row in enumerate(matrix):
        for x, black in enumerate(row):
            if black:
                box = (
                    x * module,
                    y * module,
                    (x + 1) * module - 1,
                    (y + 1) * module - 1,
                )
                draw.rectangle(box, fill="black")
    return result


def qr_image(url: str, width: int, dpi: int) -> Image.Image:
    code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M, border=4, box_size=1
    )
    code.add_data(url)
    code.make(fit=True)
    matrix = code.get_matrix()
    size = len(matrix)
    # Aim for 35 mm, preserving integral modules and the QR quiet zone.
    target = min(width, max(size, round(35 * dpi / 25.4)))
    module = target // size
    if module < 1:
        raise ValueError("printer is too narrow for the fallback QR code")
    return draw_qr(matrix, module)


def fontconfig_font(style: str, size: int) -> Font:
    output = subprocess.run(
        ["fc-match", "-f", "%{file}\n%{index}\n", f"sans:style={style}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=3,
    ).stdout.splitlines()
    return ImageFont.truetype(output[0], size, index=int(output[1]))


def find_font(style: str, size: int) -> Font:
    try:
        return fontconfig_font(style, size)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    names = {
        "Regular": "DejaVuSans.ttf",
        "Bold": "DejaVuSans-Bold.ttf",
        "Italic": "DejaVuSans-Oblique.ttf",
    }
    try:
        return ImageFont.truetype(names[style], size)
    except OSError:
        return ImageFont.load_default(size=size)


def split_word(
    word: str, draw: ImageDraw.ImageDraw, font: Font, width: int
) -> list[str]:
    parts = []
    line = ""
    for char in word:
        if line and draw.textlength(line + char, font=font) > width:
            parts.append(line)
            line = ""
        line += char
    return parts + [line]


def wrap_paragraph(
    text: str, draw: ImageDraw.ImageDraw, font: Font, width: int
) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=font) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        parts = split_word(word, draw, font, width)
        lines.extend(parts[:-1])
        line = parts[-1]
    return lines + [line] if line or not text.strip() else lines


def wrap_text(text: str, font: Font, max_width: int) -> list[str]:
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    return [
        line
        for paragraph in text.split("\n")
        for line in wrap_paragraph(paragraph, draw, font, max_width)
    ]


CaptionLine = tuple[str, Font, int]


def caption_lines(comic: Comic, width: int, dpi: int) -> list[CaptionLine]:
    number = f"xkcd #{comic.number}" if comic.number is not None else "xkcd"
    fields = (
        (number, "Regular", 20, 26),
        (comic.title, "Bold", 22, 28),
        (comic.alt, "Italic", 19, 24),
    )
    lines: list[CaptionLine] = []
    for text, style, font_size, line_height in fields:
        if not text:
            continue
        font = find_font(style, max(10, round(font_size * dpi / 180)))
        height = max(12, round(line_height * dpi / 180))
        wrapped = wrap_text(text, font, width)
        lines.extend((line, font, height) for line in wrapped)
    return lines


def draw_caption(
    receipt: Image.Image, lines: list[CaptionLine], y: int
) -> None:
    draw = ImageDraw.Draw(receipt)
    for text, font, height in lines:
        draw.text(
            (receipt.width / 2, y), text, font=font, fill="black", anchor="mt"
        )
        y += height


def receipt_canvas(
    image: Image.Image, width: int, dpi: int, lines: list[CaptionLine]
) -> tuple[Image.Image, int]:
    gap = max(4, round(2.8 * dpi / 25.4))
    bottom = max(4, round(3.4 * dpi / 25.4))
    footer_y = image.height + (gap if lines else 0)
    height = footer_y + sum(line[2] for line in lines) + bottom
    receipt = Image.new("RGB", (width, height), "white")
    receipt.paste(image, ((width - image.width) // 2, 0))
    return receipt, footer_y


def render_receipt(
    image: Image.Image,
    comic: Comic,
    width: int,
    dpi: int,
    no_text: bool,
    upright: bool,
) -> Image.Image:
    margin = max(4, round(1.7 * dpi / 25.4))
    lines = [] if no_text else caption_lines(comic, width - 2 * margin, dpi)
    receipt, footer_y = receipt_canvas(image, width, dpi, lines)
    draw_caption(receipt, lines, footer_y)
    if not upright:
        receipt = receipt.transpose(Image.Transpose.ROTATE_180)
    grayscale = ImageOps.invert(receipt.convert("L"))
    return grayscale.convert("1", dither=Image.Dither.FLOYDSTEINBERG)


def write_all(device: BinaryIO, data: bytes) -> None:
    remaining = memoryview(data)
    while remaining:
        written = device.write(remaining)
        if not written:
            raise OSError("printer stopped accepting data")
        remaining = remaining[written:]


def raster_header(row_bytes: int, height: int) -> bytes:
    return bytes(
        (
            0x1D,
            0x76,
            0x30,
            0,
            row_bytes % 256,
            row_bytes // 256,
            height % 256,
            height // 256,
        )
    )


def print_bitmap(
    bitmap: Image.Image, device_path: str, *, cut: bool = True
) -> None:
    width = bitmap.width
    if width % 8 or bitmap.mode != "1":
        raise ValueError("printer bitmap must be 1-bit and byte-aligned")
    # Do not create or truncate a file if the device path is wrong.
    fd = os.open(device_path, os.O_WRONLY)
    with os.fdopen(fd, "wb", buffering=0) as device:
        try:
            fcntl.flock(device.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError(f"printer {device_path} is busy") from exc
        write_all(device, b"\x1b\x40\x1b\x61\x01")
        for top in range(0, bitmap.height, 128):
            part = bitmap.crop((0, top, width, min(top + 128, bitmap.height)))
            write_all(device, raster_header(width // 8, part.height))
            write_all(device, part.tobytes())
        write_all(device, b"\n\n\n\n\n")
        if cut:
            write_all(device, b"\x1d\x56\x00")


class PreparationError(Exception):
    """The comic or its QR fallback cannot be prepared for printing."""


class PrinterError(Exception):
    """A print job failed and must not be retried automatically."""


IMAGE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    UnidentifiedImageError,
    Image.DecompressionBombError,
    Image.DecompressionBombWarning,
)


def parse_options(argv: list[str] | None) -> tuple[argparse.Namespace, int]:
    argument_parser = parser()
    args = argument_parser.parse_args(argv)
    if args.watch and (args.issue is not None or args.number is not None):
        argument_parser.error("--watch cannot be combined with a comic number")
    if not args.watch and (
        args.interval is not None or args.state_file is not None
    ):
        argument_parser.error("--interval and --state-file require --watch")
    if args.min_scale is not None and args.min_scale > args.max_scale:
        argument_parser.error("--min-scale cannot exceed --max-scale")
    try:
        width = printable_width(
            args.paper_width, args.dpi, args.printable_dots
        )
    except ValueError as exc:
        argument_parser.error(str(exc))
    return args, width


def fallback_image(
    comic: Comic, args: argparse.Namespace, width: int, reason: Exception
) -> Image.Image:
    message = f"cannot render comic image ({reason})"
    if args.no_text:
        raise PreparationError(f"{message}; --no-text prevents QR fallback")
    print(
        f"pxkcd: {message}; printing a QR code for {comic.url}",
        file=sys.stderr,
    )
    try:
        return qr_image(comic.url, width, args.dpi)
    except (ValueError, qrcode.exceptions.DataOverflowError) as exc:
        raise PreparationError(
            f"cannot render fallback QR code: {exc}"
        ) from exc


def prepare_content(
    args: argparse.Namespace, width: int, comic: Comic | None = None
) -> tuple[Comic, Image.Image, bool]:
    number = args.number if args.number is not None else args.issue
    supplied = comic is not None
    if comic is None:
        comic = Comic(number)
    try:
        if not supplied:
            comic = fetch_comic(number)
        image = load_image(comic.image_url)
        image, scale, rotated = fit_image(
            image, width, args.max_scale, args.min_scale
        )
        if args.verbose:
            print(
                f"xkcd #{comic.number}: {comic.title}; "
                f"image scale {scale:.3f}x; rotated 90°: {rotated}",
                file=sys.stderr,
            )
        return comic, image, False
    except IMAGE_ERRORS as exc:
        return comic, fallback_image(comic, args, width, exc), True


def send_receipt(
    comic: Comic,
    image: Image.Image,
    args: argparse.Namespace,
    width: int,
    fallback: bool,
) -> None:
    bitmap = render_receipt(
        image, comic, width, args.dpi, args.no_text, args.upright
    )
    if args.verbose:
        suffix = " (QR fallback)" if fallback else ""
        print(
            f"Printing {bitmap.width} × {bitmap.height} dots "
            f"to {args.device}{suffix}",
            file=sys.stderr,
        )
    print_bitmap(bitmap, args.device, cut=args.cut)


def default_state_file() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return base / "pxkcd" / "last-issue"


@contextmanager
def watch_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError(
                f"another watcher holds the lock for {path}"
            ) from exc
        yield


def read_progress(path: Path) -> int | None:
    try:
        value = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return None
    try:
        number = int(value)
        if number <= 0:
            raise ValueError
    except ValueError as exc:
        raise ValueError(f"invalid watch progress in {path}") from exc
    return number


def write_progress(path: Path, number: int) -> None:
    # Replace atomically, so interruption cannot leave a partial progress file.
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="ascii", dir=path.parent, delete=False
        ) as file:
            name = file.name
            file.write(f"{number}\n")
        os.replace(name, path)
    finally:
        if name is not None and os.path.exists(name):
            os.unlink(name)


def fetch_for_watch(number: int | None) -> Comic | None:
    try:
        return fetch_comic(number)
    except IMAGE_ERRORS as exc:
        print(f"pxkcd: watch check failed: {exc}", file=sys.stderr)
        return None


def print_watched_comic(
    comic: Comic, args: argparse.Namespace, width: int, path: Path
) -> None:
    comic, image, fallback = prepare_content(args, width, comic)
    try:
        send_receipt(comic, image, args, width, fallback)
    except (OSError, ValueError) as exc:
        raise PrinterError(str(exc)) from exc
    assert comic.number is not None
    write_progress(path, comic.number)


def check_for_new_comics(
    args: argparse.Namespace, width: int, path: Path, progress: int | None
) -> int | None:
    latest = fetch_for_watch(None)
    if latest is None:
        return progress
    assert latest.number is not None
    if progress is None:
        write_progress(path, latest.number)
        if args.verbose:
            print(f"Watching after xkcd #{latest.number}", file=sys.stderr)
        return latest.number
    while progress < latest.number:
        number = progress + 1
        # xkcd #404 is intentionally absent.
        if number == 404:
            progress = number
            continue
        comic = latest if number == latest.number else fetch_for_watch(number)
        if comic is None:
            break
        print_watched_comic(comic, args, width, path)
        progress = number
    return progress


def watch(args: argparse.Namespace, width: int) -> int:
    path = args.state_file or default_state_file()
    interval = args.interval if args.interval is not None else 3600
    try:
        with watch_lock(path):
            progress = read_progress(path)
            while True:
                progress = check_for_new_comics(args, width, path, progress)
                time.sleep(interval)
    except KeyboardInterrupt:
        return 0
    except PrinterError as exc:
        print(f"pxkcd: printing failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, UnicodeError, PreparationError) as exc:
        print(f"pxkcd: watch stopped: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args, width = parse_options(argv)
    if args.watch:
        return watch(args, width)
    try:
        comic, image, fallback = prepare_content(args, width)
    except PreparationError as exc:
        print(f"pxkcd: {exc}", file=sys.stderr)
        return 1
    try:
        send_receipt(comic, image, args, width, fallback)
    except (OSError, ValueError) as exc:
        # A partial printer job must not be retried automatically.
        print(f"pxkcd: printing failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
