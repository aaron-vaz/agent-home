"""Tests for kb/health/html.py. Only the kb dir goes on sys.path; the real monitor dir is never touched."""
import os
import re
import stat
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
from health import cli, health, html  # noqa: E402
from health.tests import test_cli, test_health  # noqa: E402

EVIL = '<script>alert(1)</script>"onload=alert(1) javascript:x http://x HTTPS://y //z\x00\x07\x1b[2J'


def hostile():
    card = {"id": EVIL, "title": EVIL, "level": EVIL, "reasons": [EVIL, "card-error", 5, None, {"a": 1}],
            "figures": {EVIL: EVIL, "n": 3}}
    return {"version": 1, "generated": EVIL, "level": EVIL, "cards": [card],
            "usage": {"days": EVIL, "searches": EVIL, "searches_by_kind": {EVIL: EVIL}},
            "pushes": {"days": EVIL, "session": EVIL, "repush": EVIL, EVIL: EVIL}, EVIL: EVIL}


class UrlAsserts:
    def assertNoUrl(self, text):
        self.assertNotIn("http://", text.lower())
        self.assertNotIn("https://", text.lower())
        self.assertNotIn("url=", text.lower())
        self.assertNotRegex(text, r"(?i)\b(src|href)\s*=")

    def assertRefreshOnce(self, text):
        self.assertEqual(1, text.count("http-equiv"))
        self.assertEqual(['<meta http-equiv="refresh" content="300">'], re.findall(r"<meta[^>]*>", text.replace('<meta charset="utf-8">', "")))
        self.assertEqual(300, html.REFRESH_SECONDS)


class RenderTests(UrlAsserts, unittest.TestCase):
    def assertSafe(self, text):
        self.assertNotIn("<script", text.lower())
        self.assertNoUrl(text)
        self.assertRefreshOnce(text)
        self.assertNotIn("http", text.replace('http-equiv="refresh"', "").lower())
        self.assertNotRegex(text, r"(?i)\son[a-z]+\s*=")
        self.assertNotRegex(text, r"(?i)<(link|img|iframe)")

    def test_normal_snapshot(self):
        # Given
        snap = test_cli.snapshot("warn", [test_cli.card("hooks", "ok"), test_cli.card("recording", "warn", ["log-stale"])])
        snap["cards"][1]["figures"] = {"rows_7d": 4}
        snap["pushes"]["repush"] = 9
        # When
        text = html.render(snap)
        # Then
        self.assertTrue(text.startswith("<!DOCTYPE html>"))
        self.assertIn("Mnemosyne", text)
        self.assertIn(health.TITLES["recording"], text)
        self.assertIn(health.REASON_TEXT["log-stale"], text)
        self.assertIn('class="badge warn"', text)
        self.assertLess(text.index(health.TITLES["hooks"]), text.index(health.TITLES["recording"]))
        self.assertIn("Reinjections after compaction", text)
        self.assertSafe(text)

    def test_reinjections_are_not_in_the_session_table(self):
        # Given
        snap = test_cli.snapshot("ok")
        snap["pushes"]["repush"] = 77
        # When
        text = html.render(snap)
        # Then
        sessions = text.split("<h2>Pushes", 1)[1].split("</section>", 1)[0]
        self.assertNotIn("77", sessions)
        self.assertIn("77", text)

    def test_unknown_reason_shows_escaped_code(self):
        # Given
        snap = test_cli.snapshot("bad", [test_cli.card("hooks", "bad", ["made-up<b>"])])
        # When
        text = html.render(snap)
        # Then
        self.assertIn("made-up&lt;b&gt;", text)

    def test_hostile_snapshot(self):
        # When
        text = html.render(hostile())
        # Then
        self.assertSafe(text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertIn("&quot;onload=", text)
        self.assertIn(health.REASON_TEXT["card-error"], text)
        self.assertNotRegex(text, "[\x00-\x08\x0b-\x1f\x7f]")
        classes = set(re.findall(r'class="([^"]*)"', text))
        for value in classes:
            for name in value.split():
                self.assertIn(name, {"badge", "neutral", "ok", "warn", "bad", "unknown", "muted"})
        self.assertIn('class="badge unknown"', text)

    def test_level_whitelist(self):
        for level, expected in (("neutral", "neutral"), ("ok", "ok"), ("warn", "warn"), ("bad", "bad"),
                                ("OK", "unknown"), ("ok bad", "unknown"), (None, "unknown"), (["ok"], "unknown")):
            self.assertIn('class="badge %s"' % expected, html.render({"level": level}), level)

    def test_garbage_does_not_raise(self):
        for snap in (None, {}, [], "text", 5, {"cards": None}, {"cards": "abc"}, {"cards": [None, 1, "x", [], {}]},
                     {"cards": [{"reasons": "abc", "figures": [1, 2], "title": None, "level": 3}]},
                     {"usage": [], "pushes": None}, {"usage": {"searches_by_kind": []}, "pushes": {"days": None}},
                     {"cards": [{"reasons": [[], {}], "figures": {"a": {"b": [1]}}}]}):
            text = html.render(snap)
            self.assertIn("Mnemosyne", text)
            self.assertSafe(text)

    def test_self_contained(self):
        # When
        text = html.render(test_cli.snapshot("ok"))
        # Then
        self.assertEqual(1, text.count("<style>"))
        self.assertNotIn("@import", text)
        self.assertNotIn("url(", text)
        self.assertNotIn("//", text)


class ReportEndToEnd(UrlAsserts, test_cli.CliBase):
    def test_report_writes_real_html_private(self):
        # Given
        self.say("status.txt", test_health.STATUS_OK.format(last=test_health.iso(-3600), result="ok"))
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        report = os.path.join(self.monitor, "report.html")
        # When
        code, out, _ = self.run_cli("report")
        # Then
        self.assertEqual((0, report + "\n"), (code, out))
        self.assertEqual(0o600, stat.S_IMODE(os.stat(report).st_mode))
        with open(report) as handle:
            text = handle.read()
        self.assertIn("Mnemosyne", text)
        self.assertIn(health.TITLES["hooks"], text)
        self.assertNotIn("<script", text.lower())
        self.assertNoUrl(text)
        self.assertRefreshOnce(text)


if __name__ == "__main__":
    unittest.main()
