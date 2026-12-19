import fcntl
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont

import pxkcd


class FitTests(unittest.TestCase):
    def test_default_print_width(self):
        self.assertEqual(pxkcd.printable_width(80, 180, None), 512)
        self.assertEqual(pxkcd.printable_width(58, 180, None), 352)
        self.assertEqual(pxkcd.printable_width(80, 203, 576), 576)
        with self.assertRaises(ValueError):
            pxkcd.printable_width(80, 180, 511)

    def test_upscale_to_maximum_when_it_fits(self):
        image, scale, rotated = pxkcd.fit_image(
            Image.new("RGB", (200, 300)), 512, 1.2, None
        )
        self.assertEqual(image.size, (240, 360))
        self.assertEqual(scale, 1.2)
        self.assertFalse(rotated)

    def test_rotates_when_that_improves_the_scale(self):
        image, scale, rotated = pxkcd.fit_image(
            Image.new("RGB", (1000, 400)), 512, 1.2, None
        )
        self.assertEqual(image.size, (480, 1200))
        self.assertEqual(scale, 1.2)
        self.assertTrue(rotated)

    def test_does_not_rotate_if_unnecessary(self):
        image, _, rotated = pxkcd.fit_image(
            Image.new("RGB", (300, 200)), 512, 1.2, None
        )
        self.assertEqual(image.size, (360, 240))
        self.assertFalse(rotated)

    def test_downscales_and_enforces_minimum(self):
        image, scale, _ = pxkcd.fit_image(
            Image.new("RGB", (1024, 1024)), 512, 1.2, 0.5
        )
        self.assertEqual(image.size, (512, 512))
        self.assertEqual(scale, 0.5)
        with self.assertRaisesRegex(ValueError, "below minimum"):
            pxkcd.fit_image(Image.new("RGB", (1024, 1024)), 512, 1.2, 0.6)

    def test_long_image_limit(self):
        with self.assertRaisesRegex(ValueError, "height"):
            pxkcd.fit_image(Image.new("RGB", (10, 30000)), 512, 1.2, None)


class RenderingTests(unittest.TestCase):
    def test_wraps_long_words_and_preserves_blank_paragraphs(self):
        font = ImageFont.load_default(size=20)
        text = "short verylongwordwithoutspaces\n\nend"
        lines = pxkcd.wrap_text(text, font, 65)
        draw = ImageDraw.Draw(Image.new("L", (1, 1)))
        self.assertIn("", lines)
        self.assertEqual(lines[-1], "end")
        for line in lines:
            self.assertLessEqual(draw.textlength(line, font=font), 65)

    def test_qr_has_white_quiet_zone_and_dark_modules(self):
        image = pxkcd.qr_image("https://xkcd.com/3335/", 512, 180)
        self.assertLessEqual(image.width, 512)
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(image.convert("L").getextrema(), (0, 255))

    def test_receipt_upside_down_and_no_text(self):
        comic = pxkcd.Comic(3335, "Restrictions", "Alt text")
        image = Image.new("RGB", (50, 80), "black")
        normal = pxkcd.render_receipt(image, comic, 512, 180, True, True)
        rotated = pxkcd.render_receipt(image, comic, 512, 180, True, False)
        upright = normal.transpose(Image.Transpose.ROTATE_180)
        difference = ImageChops.difference(upright, rotated)
        self.assertIsNone(difference.getbbox())
        self.assertEqual(normal.size, (512, 80 + 24))
        self.assertEqual(normal.getpixel((256, 0)), 255)
        self.assertEqual(rotated.getpixel((256, rotated.height - 1)), 255)
        with_text = pxkcd.render_receipt(image, comic, 512, 180, False, True)
        self.assertGreater(with_text.height, normal.height)
        self.assertEqual(with_text.getpixel((256, 0)), 255)

    def test_escpos_output_has_raster_chunks(self):
        bitmap = Image.new("1", (512, 130), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "receipt")
            with open(path, "wb"):
                pass
            pxkcd.print_bitmap(bitmap, path)
            with open(path, "rb") as file:
                result = file.read()
        self.assertTrue(result.startswith(b"\x1b\x40\x1b\x61\x01"))
        self.assertEqual(result[5:13], b"\x1dv0\x00\x40\x00\x80\x00")
        offset = 13 + 128 * 64
        self.assertEqual(
            result[offset : offset + 8], b"\x1dv0\x00\x40\x00\x02\x00"
        )
        self.assertTrue(result.endswith(b"\n" * 5 + b"\x1d\x56\x00"))

    def test_escpos_output_without_cut(self):
        bitmap = Image.new("1", (512, 10), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "receipt")
            with open(path, "wb"):
                pass
            pxkcd.print_bitmap(bitmap, path, cut=False)
            with open(path, "rb") as file:
                result = file.read()
        expected = (
            b"\x1b\x40\x1b\x61\x01"
            + pxkcd.raster_header(64, 10)
            + bitmap.tobytes()
            + b"\n" * 5
        )
        self.assertEqual(result, expected)

    def test_missing_printer_path_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "missing-printer")
            with self.assertRaises(FileNotFoundError):
                pxkcd.print_bitmap(Image.new("1", (512, 10)), path)
            self.assertFalse(os.path.exists(path))

    def test_busy_printer_is_not_written(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "receipt")
            with open(path, "wb") as device:
                fcntl.flock(device, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(OSError, "busy"):
                    pxkcd.print_bitmap(Image.new("1", (512, 10)), path)
            with open(path, "rb") as device:
                self.assertEqual(device.read(), b"")
            pxkcd.print_bitmap(Image.new("1", (512, 10)), path)
            self.assertGreater(os.path.getsize(path), 0)

    def test_write_all_handles_short_writes(self):
        class ShortWriter:
            def __init__(self):
                self.data = b""

            def write(self, data):
                chunk = bytes(data[:3])
                self.data += chunk
                return len(chunk)

        writer = ShortWriter()
        pxkcd.write_all(writer, b"abcdefghij")
        self.assertEqual(writer.data, b"abcdefghij")


class MainTests(unittest.TestCase):
    def setUp(self):
        self.comic = pxkcd.Comic(
            3335, "Restrictions", "Alt text", "https://example.com/image.png"
        )
        self.image = Image.new("RGB", (100, 150), "white")

    def test_latest_api_url(self):
        data = {
            "num": 3335,
            "safe_title": "Restrictions",
            "alt": "Alt",
            "img": "https://example.com/a.png",
        }
        response = json.dumps(data).encode()
        downloader = patch.object(pxkcd, "download", return_value=response)
        with downloader as download:
            comic = pxkcd.fetch_comic(None)
        download.assert_called_once_with("https://xkcd.com/info.0.json")
        self.assertEqual(comic.number, 3335)

    def test_default_success_without_qr(self):
        fetch_comic = patch.object(
            pxkcd, "fetch_comic", return_value=self.comic
        )
        with (
            fetch_comic as fetch,
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(pxkcd, "qr_image") as qr,
            patch.object(pxkcd, "print_bitmap") as printer,
        ):
            self.assertEqual(pxkcd.main([]), 0)
        fetch.assert_called_once_with(None)
        qr.assert_not_called()
        self.assertEqual(printer.call_count, 1)
        self.assertEqual(printer.call_args.args[1], "/dev/usb/lp0")
        self.assertTrue(printer.call_args.kwargs["cut"])

    def test_cut_option_can_be_disabled_and_enabled(self):
        for options, expected in ((["--no-cut"], False), (["--cut"], True)):
            with (
                self.subTest(options=options),
                patch.object(pxkcd, "fetch_comic", return_value=self.comic),
                patch.object(pxkcd, "load_image", return_value=self.image),
                patch.object(pxkcd, "print_bitmap") as printer,
            ):
                self.assertEqual(pxkcd.main(options), 0)
                self.assertEqual(printer.call_args.kwargs["cut"], expected)

    def test_minimum_scale_uses_qr(self):
        large_image = Image.new("RGB", (1024, 1024))
        bitmap = Image.new("1", (512, 10))
        render_receipt = patch.object(
            pxkcd, "render_receipt", return_value=bitmap
        )
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic),
            patch.object(pxkcd, "load_image", return_value=large_image),
            patch.object(pxkcd, "qr_image", return_value=self.image) as qr,
            render_receipt as render,
            patch.object(pxkcd, "print_bitmap"),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(["3335", "--min-scale", "0.7"]), 0)
        qr.assert_called_once_with("https://xkcd.com/3335/", 512, 180)
        self.assertFalse(render.call_args.args[4])

    def test_unprintable_with_no_text_is_an_error(self):
        load_image = patch.object(
            pxkcd, "load_image", side_effect=OSError("bad image")
        )
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic),
            load_image,
            patch.object(pxkcd, "qr_image") as qr,
            patch.object(pxkcd, "print_bitmap") as printer,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(["3335", "--no-text"]), 1)
        qr.assert_not_called()
        printer.assert_not_called()

    def test_metadata_failure_uses_requested_url(self):
        with (
            patch.object(pxkcd, "fetch_comic", side_effect=OSError("offline")),
            patch.object(pxkcd, "qr_image", return_value=self.image) as qr,
            patch.object(pxkcd, "print_bitmap"),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(["-n", "3335"]), 0)
        qr.assert_called_once_with("https://xkcd.com/3335/", 512, 180)

    def test_printer_failure_does_not_attempt_qr_retry(self):
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic),
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(
                pxkcd, "print_bitmap", side_effect=PermissionError("denied")
            ) as printer,
            patch.object(pxkcd, "qr_image") as qr,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main([]), 1)
        qr.assert_not_called()
        self.assertEqual(printer.call_count, 1)

    def test_invalid_scale_options(self):
        with (
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as result,
        ):
            pxkcd.main(["--min-scale", "2", "--max-scale", "1"])
        self.assertEqual(result.exception.code, 2)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = os.path.join(self.directory.name, "progress")
        self.options = [
            "--watch",
            "--state-file",
            self.state,
            "--interval",
            "1",
        ]
        self.image = Image.new("RGB", (10, 10), "white")

    def comic(self, number):
        return pxkcd.Comic(number, image_url="https://example.com/image.png")

    def test_cut_setting_applies_to_each_watched_comic(self):
        for cut_option, expected in (("--cut", True), ("--no-cut", False)):
            with self.subTest(cut_option=cut_option):
                with open(self.state, "w") as state:
                    state.write("10\n")
                with (
                    patch.object(
                        pxkcd,
                        "fetch_comic",
                        side_effect=[self.comic(12), self.comic(11)],
                    ),
                    patch.object(pxkcd, "load_image", return_value=self.image),
                    patch.object(pxkcd, "print_bitmap") as printer,
                    patch.object(
                        pxkcd.time, "sleep", side_effect=KeyboardInterrupt
                    ),
                ):
                    result = pxkcd.main([*self.options, cut_option])
                    self.assertEqual(result, 0)
                self.assertEqual(printer.call_count, 2)
                self.assertEqual(
                    [call.kwargs["cut"] for call in printer.call_args_list],
                    [expected, expected],
                )

    def test_initial_baseline_and_no_duplicate(self):
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic(10)),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(
                pxkcd.time, "sleep", side_effect=[None, KeyboardInterrupt]
            ),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        printer.assert_not_called()
        with open(self.state) as state:
            self.assertEqual(state.read(), "10\n")

    def test_catches_up_in_order_and_reuses_latest_metadata(self):
        with open(self.state, "w") as state:
            state.write("10\n")
        with (
            patch.object(
                pxkcd,
                "fetch_comic",
                side_effect=[self.comic(13), self.comic(11), self.comic(12)],
            ) as fetch,
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(pxkcd.time, "sleep", side_effect=KeyboardInterrupt),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list], [None, 11, 12]
        )
        self.assertEqual(
            [call.args[0].number for call in printer.call_args_list],
            [11, 12, 13],
        )
        with open(self.state) as state:
            self.assertEqual(state.read(), "13\n")

    def test_metadata_failure_retries_without_printing_a_homepage_qr(self):
        with (
            patch.object(
                pxkcd,
                "fetch_comic",
                side_effect=[OSError("offline"), self.comic(10)],
            ),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(
                pxkcd.time, "sleep", side_effect=[None, KeyboardInterrupt]
            ),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        printer.assert_not_called()
        with open(self.state) as state:
            self.assertEqual(state.read(), "10\n")

    def test_printer_failure_stops_without_advancing(self):
        with open(self.state, "w") as state:
            state.write("10\n")
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic(11)),
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(
                pxkcd, "send_receipt", side_effect=OSError("printer")
            ) as printer,
            patch.object(pxkcd.time, "sleep") as sleep,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 1)
        printer.assert_called_once()
        sleep.assert_not_called()
        with open(self.state) as state:
            self.assertEqual(state.read(), "10\n")

    def test_intermediate_metadata_failure_preserves_completed_progress(self):
        with open(self.state, "w") as state:
            state.write("10\n")
        with (
            patch.object(
                pxkcd,
                "fetch_comic",
                side_effect=[
                    self.comic(13),
                    self.comic(11),
                    OSError("offline"),
                    self.comic(13),
                    self.comic(12),
                ],
            ),
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(
                pxkcd.time, "sleep", side_effect=[None, KeyboardInterrupt]
            ),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        self.assertEqual(
            [call.args[0].number for call in printer.call_args_list],
            [11, 12, 13],
        )
        with open(self.state) as state:
            self.assertEqual(state.read(), "13\n")

    def test_watch_uses_issue_specific_qr_for_bad_image(self):
        with open(self.state, "w") as state:
            state.write("10\n")
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic(11)),
            patch.object(
                pxkcd, "load_image", side_effect=OSError("bad image")
            ),
            patch.object(pxkcd, "qr_image", return_value=self.image) as qr,
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(pxkcd.time, "sleep", side_effect=KeyboardInterrupt),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        qr.assert_called_once_with("https://xkcd.com/11/", 512, 180)
        self.assertTrue(printer.call_args.args[4])

    def test_progress_write_failure_stops_without_retrying_print(self):
        with open(self.state, "w") as state:
            state.write("10\n")
        with (
            patch.object(pxkcd, "fetch_comic", return_value=self.comic(11)),
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(pxkcd, "write_progress", side_effect=OSError("disk")),
            patch.object(pxkcd.time, "sleep") as sleep,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 1)
        printer.assert_called_once()
        sleep.assert_not_called()

    def test_skips_missing_404(self):
        with open(self.state, "w") as state:
            state.write("403\n")
        with (
            patch.object(
                pxkcd, "fetch_comic", return_value=self.comic(405)
            ) as fetch,
            patch.object(pxkcd, "load_image", return_value=self.image),
            patch.object(pxkcd, "send_receipt") as printer,
            patch.object(pxkcd.time, "sleep", side_effect=KeyboardInterrupt),
        ):
            self.assertEqual(pxkcd.main(self.options), 0)
        fetch.assert_called_once_with(None)
        self.assertEqual(printer.call_args.args[0].number, 405)

    def test_invalid_state_and_concurrent_watcher_fail_safely(self):
        with open(self.state, "w") as state:
            state.write("invalid")
        with (
            redirect_stderr(io.StringIO()),
            patch.object(pxkcd, "fetch_comic") as fetch,
        ):
            self.assertEqual(pxkcd.main(self.options), 1)
        fetch.assert_not_called()
        with (
            pxkcd.watch_lock(pxkcd.Path(self.state)),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(pxkcd.main(self.options), 1)

    def test_watch_option_validation(self):
        for options in (
            ["--watch", "10"],
            ["--watch", "-n", "10"],
            ["--interval", "1"],
            ["--state-file", self.state],
            ["--watch", "--interval", "0"],
        ):
            with self.subTest(options=options), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as result:
                    pxkcd.main(options)
                self.assertEqual(result.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
