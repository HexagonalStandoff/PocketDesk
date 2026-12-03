"""Tests for pure-Python QR code matrix, OpenCV decode verification, and SVG output."""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from pocketdesk.qrcode_gen import encode_qr_matrix, qr_to_svg, qr_to_terminal


class QRCodeTests(unittest.TestCase):
    def test_qr_decodes_cleanly_across_payload_lengths(self) -> None:
        detector = cv2.QRCodeDetector()
        samples = [
            "https://10.0.0.5:8443",
            "https://192.168.1.42:8443/#pair=492817",
            "https://192.168.254.254:8443/#pair=000999&label=pocketdesk-long-url-check",
        ]
        for text in samples:
            matrix = encode_qr_matrix(text)
            n = len(matrix)
            img = np.full((n + 8, n + 8), 255, dtype=np.uint8)
            img[4:-4, 4:-4] = np.where(np.array(matrix), 0, 255)
            upscaled = cv2.resize(img, (420, 420), interpolation=cv2.INTER_NEAREST)
            decoded, _, _ = detector.detectAndDecode(upscaled)
            self.assertEqual(decoded, text)

    def test_svg_and_terminal_render(self) -> None:
        svg = qr_to_svg("https://192.168.1.10:8443/#pair=123456")
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn('fill="#0b0d10"', svg)

        term = qr_to_terminal("https://192.168.1.10:8443/#pair=123456")
        self.assertGreater(len(term.splitlines()), 10)


if __name__ == "__main__":
    unittest.main()
