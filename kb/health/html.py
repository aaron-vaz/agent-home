"""kb/mnemosyne: the self-contained HTML report. Python 3.9 stdlib only.

No script, no external URL, no event handler. The refresh meta has no url, so an open tab only re-reads the same file. Every value is escaped; a level becomes a CSS class only from a fixed list.
The escape is hand-rolled so a script run from kb/health cannot pick up the stdlib html module by accident.
"""
import re

from health import health

CLASSES = ("neutral", "ok", "warn", "bad")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
PROTOCOL = re.compile(r"http", re.IGNORECASE)
REFRESH_SECONDS = 300

STYLE = """
:root { color-scheme: light dark; --bg: #fff; --fg: #1a1a1a; --line: #d0d0d0; --neutral: #6b6b6b; --ok: #1a7f37; --warn: #9a6700; --bad: #cf222e; --unknown: #6b6b6b; }
@media (prefers-color-scheme: dark) { :root { --bg: #161616; --fg: #e6e6e6; --line: #3a3a3a; --neutral: #9a9a9a; --ok: #3fb950; --warn: #d29922; --bad: #f85149; --unknown: #9a9a9a; } }
body { font: 15px/1.5 system-ui, sans-serif; background: var(--bg); color: var(--fg); max-width: 52rem; margin: 2rem auto; padding: 0 1rem; }
h1, h2, h3 { margin: 1.2rem 0 0.4rem; }
section { border: 1px solid var(--line); border-radius: 6px; padding: 0.2rem 1rem 0.8rem; margin: 1rem 0; }
table { border-collapse: collapse; margin: 0.4rem 0; }
th, td { border: 1px solid var(--line); padding: 0.2rem 0.7rem; text-align: left; }
.badge { display: inline-block; padding: 0 0.6rem; border-radius: 1rem; border: 1px solid currentColor; font-size: 0.85em; text-transform: uppercase; }
.neutral { color: var(--neutral); } .ok { color: var(--ok); } .warn { color: var(--warn); } .bad { color: var(--bad); } .unknown { color: var(--unknown); }
.muted { color: var(--neutral); }
""".strip()


def esc(value):
    """Escape any value for HTML text or attributes. The text 'http' is written as an entity so no URL can form."""
    text = CONTROL.sub(" ", str(value))
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#x27;")
    return PROTOCOL.sub(lambda match: "&#%d;%s" % (ord(match.group(0)[0]), match.group(0)[1:]), text)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, (list, tuple)) else []


def _level_class(level):
    return level if isinstance(level, str) and level in CLASSES else "unknown"


def _badge(level):
    label = level if isinstance(level, str) and level else "unknown"
    return '<span class="badge %s">%s</span>' % (_level_class(level), esc(label))


def _table(rows, headers=None):
    head = "<tr>%s</tr>" % "".join("<th>%s</th>" % esc(h) for h in headers) if headers else ""
    body = "".join("<tr><th>%s</th><td>%s</td></tr>" % (esc(k), esc(v)) for k, v in rows)
    return "<table>%s%s</table>" % (head, body) if body else '<p class="muted">none</p>'


def _card(raw):
    card = _dict(raw)
    reasons = [r for r in _list(card.get("reasons")) if not isinstance(r, (dict, list))]
    texts = "".join("<li>%s</li>" % esc(health.REASON_TEXT.get(r, r) if isinstance(r, str) else r) for r in reasons)
    figures = _dict(card.get("figures"))
    return '<section><h2>%s %s</h2>%s%s</section>' % (
        esc(card.get("title", card.get("id", "Unknown"))), _badge(card.get("level")),
        "<ul>%s</ul>" % texts if texts else "",
        _table(figures.items()) if figures else "")


def _scalars(section, skip=()):
    return [(k, v) for k, v in _dict(section).items() if k not in skip and not isinstance(v, (dict, list))]


def _usage(raw):
    usage = _dict(raw)
    rows = _scalars(usage, ("days",))
    rows += [("searches: %s" % k, v) for k, v in _dict(usage.get("searches_by_kind")).items() if not isinstance(v, (dict, list))]
    return "<section><h2>Usage (%s d)</h2>%s</section>" % (esc(usage.get("days", "?")), _table(rows))


def _pushes(raw):
    pushes = _dict(raw)
    days = esc(pushes.get("days", "?"))
    sessions = _scalars(pushes, ("days", "repush"))
    return ("<section><h2>Pushes (%s d)</h2>%s</section>"
            "<section><h2>Reinjections after compaction (%s d)</h2>%s</section>") % (
        days, _table(sessions), days, _table([("reinjections", pushes.get("repush", 0))]))


def render(snapshot):
    """Render the snapshot as one HTML5 document. Missing keys, wrong types and extra keys never raise."""
    snap = _dict(snapshot)
    cards = "".join(_card(c) for c in _list(snap.get("cards")))
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta http-equiv="refresh" content="%d">'
            '<title>Mnemosyne health</title><style>%s</style></head><body>'
            '<h1>Mnemosyne %s</h1><p class="muted">Generated %s</p>%s%s%s</body></html>\n') % (
        REFRESH_SECONDS, STYLE, _badge(snap.get("level")), esc(snap.get("generated", "unknown")),
        cards, _usage(snap.get("usage")), _pushes(snap.get("pushes")))
