"""The span limit that the recorder tools share."""

from __future__ import annotations

import datetime
import unittest

from support import load

spans = load("spans")

UTC = datetime.UTC
END = datetime.datetime(2026, 12, 11, 23, tzinfo=UTC)


class SpanTextTest(unittest.TestCase):
    def test_the_largest_whole_unit(self) -> None:
        for span, text in (
            (datetime.timedelta(days=7), "7 days"),
            (datetime.timedelta(days=1), "1 day"),
            (datetime.timedelta(hours=1), "1 hour"),
            (datetime.timedelta(hours=36), "36 hours"),
            (datetime.timedelta(minutes=90), "90 minutes"),
            (datetime.timedelta(seconds=61), "61 seconds"),
        ):
            with self.subTest(span=span):
                self.assertEqual(spans.span_text(span), text)


class SpanRefusalTest(unittest.TestCase):
    def test_a_span_at_the_limit_passes_and_a_longer_one_refuses(self) -> None:
        limit = datetime.timedelta(days=1)
        self.assertIsNone(spans.span_refusal(END - limit, END, limit, {}))
        refusal = spans.span_refusal(
            END - limit - datetime.timedelta(seconds=1), END, limit, {}
        )
        self.assertIsNotNone(refusal)
        assert refusal is not None
        self.assertIn("1 day", refusal)
        self.assertIn("allow_long_span", refusal)
        self.assertIn("2026-12-10T22:59:59+00:00", refusal)

    def test_only_true_lifts_the_limit(self) -> None:
        limit = datetime.timedelta(hours=1)
        start = END - datetime.timedelta(days=30)
        self.assertIsNone(
            spans.span_refusal(start, END, limit, {"allow_long_span": True})
        )
        self.assertIsNotNone(
            spans.span_refusal(start, END, limit, {"allow_long_span": False})
        )

    def test_the_option_text_asks_for_an_explicit_allow(self) -> None:
        self.assertIn("explicitly allowed", spans.ALLOW_TEXT)


if __name__ == "__main__":
    unittest.main()
