"""
rms_pdf.py - dependency-free PDF report for the RMS Step 6 results (pure Python, standard Helvetica fonts).

    pdf_bytes = build_report_pdf(state, persp="GR", ept="OEP", rp=250, mode="pct", compact=True)

Page 1 : headline (Quote AAL, marginal impact at the chosen return period in BOTH % and USD), the marginal-impact
         lines, the loss table and statistics.   Then Exposure, EQ hazard (+ flood), Top locations, RDS events.
"""
from __future__ import annotations

import math
import zlib
from datetime import datetime

from rms_results import RP_LIST, EVENT_MAP, to_num
from rms_workbook import (breakdown_data, top_data, hazard_tier, _category_rows, _stories_rows, HAZ_LEVEL_ORDER,
                          SOIL_ORDER, STORIES_ORDER, YEAR_ORDER, RESOLUTION_ORDER, TARGET_RP)

PW, PH = 595.28, 841.89            # A4 portrait, points
MX, TOP, BOT = 36.0, 40.0, 46.0    # side margin, top margin, bottom margin
CW = PW - 2 * MX                   # content width

NAVY, BLUE, ORANGE, RED, GREEN = (20, 48, 77), (76, 120, 168), (245, 133, 24), (214, 69, 62), (46, 160, 67)
GREY, LGREY, MGREY, DARK = (110, 118, 129), (242, 244, 247), (205, 210, 217), (33, 37, 41)
TIER_FILL = {"RED": (255, 199, 206), "AMBER": (255, 230, 153), "GREEN": (198, 239, 206), "PINK": (255, 175, 215)}
MMI_ORDER = ["Extreme", "Violent", "Severe", "Very Strong", "Strong", "Moderate", "Light", "Weak", "Not Felt", "Unknown"]

# Helvetica advance widths for ASCII 32..126 (1/1000 em)
_W = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
      556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
      1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
      667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
      333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
      556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]

_FIX = {"→": "->", "←": "<-", "≥": ">=", "≤": "<=", "✓": "ok", "’": "'", "‘": "'", "“": '"', "”": '"', "\u00a0": " ",
        "…": "...", "−": "-"}


def _clean(s) -> str:
    s = "" if s is None else str(s)
    for a, b in _FIX.items():
        s = s.replace(a, b)
    return s


def _bytes(s: str) -> bytes:
    return _clean(s).encode("cp1252", "replace")


def tw(s, size, bold=False) -> float:
    w = sum(_W[c - 32] if 32 <= c <= 126 else 556 for c in _bytes(s))
    return w * size / 1000.0 * (1.07 if bold else 1.0)


def _esc(s: str) -> str:
    b = _bytes(s).decode("latin-1")
    return b.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def fit(s, size, maxw, bold=False) -> str:
    s = _clean(s)
    if tw(s, size, bold) <= maxw:
        return s
    while s and tw(s + "..", size, bold) > maxw:
        s = s[:-1]
    return s + ".."


def wrap(s, size, maxw, bold=False) -> list:
    out, line = [], ""
    for word in _clean(s).split():
        t = (line + " " + word).strip()
        if tw(t, size, bold) <= maxw or not line:
            line = t
        else:
            out.append(line)
            line = word
    if line:
        out.append(line)
    return out or [""]


# ---------------------------------------------------------------------------------------------------------------
# minimal PDF writer
# ---------------------------------------------------------------------------------------------------------------
class Pdf:
    def __init__(self, title="Report"):
        self.pages, self.cur, self.title = [], None, title
        self.new_page()

    def new_page(self):
        self.cur = []
        self.pages.append(self.cur)

    @staticmethod
    def _c(rgb):
        return "%.3f %.3f %.3f" % tuple(v / 255.0 for v in rgb)

    def text(self, x, y, s, size=9, bold=False, color=DARK, align="l", italic=False):
        w = tw(s, size, bold)
        if align == "r":
            x -= w
        elif align == "c":
            x -= w / 2
        f = "F2" if bold else ("F3" if italic else "F1")
        self.cur.append("BT /%s %.2f Tf %s rg %.2f %.2f Td (%s) Tj ET" % (f, size, self._c(color), x, PH - y, _esc(s)))

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.6):
        op = []
        if fill:
            op.append("%s rg" % self._c(fill))
        if stroke:
            op.append("%s RG %.2f w" % (self._c(stroke), lw))
        paint = "B" if (fill and stroke) else ("f" if fill else "S")
        self.cur.append(" ".join(op) + " %.2f %.2f %.2f %.2f re %s" % (x, PH - y - h, w, h, paint))

    def line(self, x1, y1, x2, y2, color=MGREY, lw=0.6, dash=None):
        d = "[%s] 0 d" % dash if dash else "[] 0 d"
        self.cur.append("%s %s RG %.2f w %.2f %.2f m %.2f %.2f l S" % (d, self._c(color), lw, x1, PH - y1, x2, PH - y2))

    def poly(self, pts, color=BLUE, lw=2.0):
        if len(pts) < 2:
            return
        seg = "%.2f %.2f m " % (pts[0][0], PH - pts[0][1]) + " ".join("%.2f %.2f l" % (x, PH - y) for x, y in pts[1:])
        self.cur.append("1 J 1 j [] 0 d %s RG %.2f w %s S" % (self._c(color), lw, seg))

    def dot(self, cx, cy, r, fill=BLUE, stroke=None):
        k, y = 0.5523 * r, PH - cy
        p = ("%.2f %.2f m %.2f %.2f %.2f %.2f %.2f %.2f c %.2f %.2f %.2f %.2f %.2f %.2f c "
             "%.2f %.2f %.2f %.2f %.2f %.2f c %.2f %.2f %.2f %.2f %.2f %.2f c") % (
            cx + r, y, cx + r, y + k, cx + k, y + r, cx, y + r, cx - k, y + r, cx - r, y + k, cx - r, y,
            cx - r, y - k, cx - k, y - r, cx, y - r, cx + k, y - r, cx + r, y - k, cx + r, y)
        op = "%s rg" % self._c(fill)
        if stroke:
            op += " %s RG 1 w" % self._c(stroke)
        self.cur.append("%s %s %s" % (op, p, "B" if stroke else "f"))

    def output(self, footer_left="") -> bytes:
        n = len(self.pages)
        for i, pg in enumerate(self.pages, 1):
            self.cur = pg
            self.line(MX, PH - 30, PW - MX, PH - 30, MGREY, 0.5)
            self.text(MX, PH - 20, footer_left, 7, color=GREY)
            self.text(PW - MX, PH - 20, "Page %d of %d" % (i, n), 7, color=GREY, align="r")
        objs = []

        def add(b):
            objs.append(b if isinstance(b, bytes) else b.encode("latin-1"))
            return len(objs)
        add("<< /Type /Catalog /Pages 2 0 R >>")
        add("")                                                       # pages dict, filled below
        for base in ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"):
            add("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % base)
        kids = []
        for pg in self.pages:
            data = zlib.compress("\n".join(pg).encode("latin-1", "replace"), 6)
            cid = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
            pid = add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Contents %d 0 R /Resources << /Font "
                      "<< /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> >>" % (PW, PH, cid))
            kids.append("%d 0 R" % pid)
        objs[1] = ("<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), " ".join(kids))).encode("latin-1")
        info = add("<< /Title (%s) /Producer (RMS LOC/ACC File Builder) >>" % _esc(self.title))
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, b in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + b + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, info, xref)
        return bytes(out)


# ---------------------------------------------------------------------------------------------------------------
# formatting
# ---------------------------------------------------------------------------------------------------------------
def _n(v) -> float:
    n = to_num(v)
    return 0.0 if n is None else n


def fm(v, compact=True) -> str:
    n = to_num(v)
    if n is None:
        return "-"
    a = abs(n)
    if compact:
        if a >= 1e9:
            return "%.2fB" % (n / 1e9)
        if a >= 1e6:
            return "%.2fM" % (n / 1e6)
        if a >= 1e4:
            return "%.1fK" % (n / 1e3)
    return "{:,.0f}".format(n)


def pc(v, d=3, sign=False) -> str:
    n = to_num(v)
    if n is None:
        return "-"
    return ("%+." + str(d) + "f%%") % (n * 100) if sign else ("%." + str(d) + "f%%") % (n * 100)


def _ep(d, p, t):
    arr = ((d or {}).get("epDict") or {}).get("%s_%s" % (p, t))
    return None if arr is None else [to_num(x) or 0.0 for x in arr]


def _stat(d, p):
    return ((d or {}).get("statsDict") or {}).get(p, (None, None, None))


def nice_ticks(lo, hi, n=5):
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw), default=mag)
    a = math.floor(lo / step) * step
    ticks, v = [], a
    while v <= hi + step * 0.999:
        ticks.append(v)
        v += step
        if len(ticks) > 12:
            break
    return ticks


# ---------------------------------------------------------------------------------------------------------------
# page layout helpers
# ---------------------------------------------------------------------------------------------------------------
class Flow:
    def __init__(self, pdf):
        self.pdf, self.y = pdf, TOP

    def ensure(self, h):
        if self.y + h > PH - BOT:
            self.pdf.new_page()
            self.y = TOP

    def banner(self, text, sub=""):
        self.ensure(40)
        p = self.pdf
        p.rect(MX, self.y, CW, 24, fill=NAVY)
        p.text(MX + 10, self.y + 16.5, text, 12, True, (255, 255, 255))
        if sub:
            p.text(PW - MX - 10, self.y + 16, sub, 8, color=(200, 214, 230), align="r")
        self.y += 34

    def note(self, text, size=9, color=GREY):
        for ln in wrap(text, size, CW):
            self.ensure(size + 4)
            self.pdf.text(MX, self.y + size, ln, size, color=color)
            self.y += size + 3
        self.y += 4


def table(pdf, x, y, w, title, headers, rows, fracs, aligns, size=8, rowh=13.0, total=False, tiers=None, hl=None,
          title_size=10):
    """Draw a table; returns its height. rows = list of list[str]."""
    cols = [w * f for f in fracs]
    yy = y
    if title:
        pdf.text(x, yy + title_size, title, title_size, True)
        yy += title_size + 6
    pdf.rect(x, yy, w, rowh, fill=(228, 232, 238))
    cx = x
    for h_, cw, al in zip(headers, cols, aligns):
        pdf.text(cx + (cw - 4 if al == "r" else 4), yy + rowh - 4, fit(h_, size, cw - 8, True), size, True,
                 align="r" if al == "r" else "l")
        cx += cw
    yy += rowh
    for i, r in enumerate(rows):
        last_total = total and i == len(rows) - 1
        if hl is not None and i == hl:
            pdf.rect(x, yy, w, rowh, fill=(219, 232, 247))
        elif last_total:
            pdf.rect(x, yy, w, rowh, fill=LGREY)
        elif i % 2 == 1:
            pdf.rect(x, yy, w, rowh, fill=(250, 251, 252))
        tier = tiers[i] if tiers else None
        if tier in TIER_FILL:
            pdf.rect(x + 1, yy + 1, cols[0] - 2, rowh - 2, fill=TIER_FILL[tier])
        cx = x
        for j, (cell, cw, al) in enumerate(zip(r, cols, aligns)):
            bold = last_total or (hl is not None and i == hl)
            pdf.text(cx + (cw - 4 if al == "r" else 4), yy + rowh - 4, fit(cell, size, cw - 8, bold), size, bold,
                     align="r" if al == "r" else "l")
            cx += cw
        yy += rowh
    pdf.line(x, yy, x + w, yy, MGREY, 0.5)
    return yy - y


def table_h(rows, rowh=13.0, title=True, title_size=10):
    return (title_size + 6 if title else 0) + rowh * (len(rows) + 1) + 2


def grid(flow, blocks, cols=2, gap=18):
    """blocks: list of dict(title, headers, rows, fracs, aligns, total, tiers). Lays them out in `cols` columns."""
    w = (CW - gap * (cols - 1)) / cols
    for i in range(0, len(blocks), cols):
        chunk = blocks[i:i + cols]
        h = max(table_h(b["rows"]) for b in chunk)
        flow.ensure(h + 10)
        for j, b in enumerate(chunk):
            table(flow.pdf, MX + j * (w + gap), flow.y, w, b["title"], b["headers"], b["rows"], b["fracs"], b["aligns"],
                  total=b.get("total", False), tiers=b.get("tiers"))
        flow.y += h + 12


def line_chart(pdf, x, y, w, h, title, xs, ys, fmt_y, sel_i=None, color=ORANGE, sub="", symlog_c=None, tick_vals=None, sel_fmt=None):
    pdf.text(x, y + 10, title, 10, True)
    if sub:
        pdf.text(x + w, y + 10, sub, 7.5, color=GREY, align="r")
    left, right, top, bot = 46.0, 8.0, 22.0, 24.0
    px, py, pw, ph = x + left, y + top, w - left - right, h - top - bot
    def T(v):                                     # optional symmetric-log transform (keeps 0 and negatives)
        if not symlog_c:
            return v
        return math.copysign(math.log10(1.0 + abs(v) / symlog_c), v)
    ticks = list(tick_vals) if tick_vals else nice_ticks(min(0.0, min(ys)), max(ys), 4)
    lo, hi = T(min(ticks[0], min(ys), 0.0)), T(max(ticks[-1], max(ys)))
    if hi == lo:
        hi = lo + 1
    pdf.rect(px, py, pw, ph, fill=(252, 253, 254), stroke=MGREY, lw=0.5)
    for t in ticks:
        if T(t) < lo - 1e-9 or T(t) > hi + 1e-9:
            continue
        yy = py + ph - (T(t) - lo) / (hi - lo) * ph
        pdf.line(px, yy, px + pw, yy, (226, 230, 235), 0.4)
        pdf.text(px - 4, yy + 2.6, fmt_y(t), 7, color=GREY, align="r")
    l0, l1 = math.log10(RP_LIST[-1]), math.log10(RP_LIST[0])

    def X(rp):
        return px + (math.log10(rp) - l0) / (l1 - l0) * pw

    def Y(v):
        return py + ph - (T(v) - lo) / (hi - lo) * ph
    for rp in (2, 5, 10, 25, 50, 100, 250, 500, 1000, 5000, 10000):
        xx = X(rp)
        pdf.line(xx, py, xx, py + ph, (234, 237, 241), 0.4)
        if rp not in (500, 5000):
            pdf.text(xx, py + ph + 10, "{:,}".format(rp), 6.5, color=GREY, align="c")
    pts = [(X(a), Y(b)) for a, b in zip(xs, ys)]
    pdf.poly(pts, color, 2.2)
    for (a, b) in pts:
        pdf.dot(a, b, 2.4, color)
    if sel_i is not None:
        a, b = pts[sel_i]
        pdf.line(a, py, a, py + ph, color, 0.8, "3 2")
        pdf.dot(a, b, 4.6, color, (255, 255, 255))
        lab = (sel_fmt or fmt_y)(ys[sel_i])
        lw_ = tw(lab, 8, True) + 8
        bx = min(max(a - lw_ / 2, px), px + pw - lw_)
        pdf.rect(bx, max(b - 20, py + 1), lw_, 13, fill=color)
        pdf.text(bx + lw_ / 2, max(b - 20, py + 1) + 9.8, lab, 8, True, (255, 255, 255), "c")
    pdf.text(px + pw / 2, y + h - 2, "return period (years)", 7, color=GREY, align="c")


def bar_chart(pdf, x, y, w, h, title, labels, vals, fmt_y, sel_i=None, color=ORANGE, sub="", sel_fmt=None):
    """One bar per label (return period); the chosen one in the full colour with its value on top."""
    pdf.text(x, y + 10, title, 10, True)
    if sub:
        pdf.text(x + w, y + 10, sub, 7.5, color=GREY, align="r")
    left, right, top, bot = 46.0, 8.0, 22.0, 28.0
    px, py, pw, ph = x + left, y + top, w - left - right, h - top - bot
    ticks = nice_ticks(min(0.0, min(vals)), max(0.0, max(vals)), 4)
    lo, hi = min(ticks[0], min(vals), 0.0), max(ticks[-1], max(vals), 0.0)
    if hi == lo:
        hi = lo + 1
    pdf.rect(px, py, pw, ph, fill=(252, 253, 254), stroke=MGREY, lw=0.5)

    def Y(v):
        return py + ph - (v - lo) / (hi - lo) * ph
    for t in ticks:
        if t < lo - 1e-9 or t > hi + 1e-9:
            continue
        pdf.line(px, Y(t), px + pw, Y(t), (226, 230, 235), 0.4)
        pdf.text(px - 4, Y(t) + 2.6, fmt_y(t), 7, color=GREY, align="r")
    n = len(vals)
    slot = pw / n
    bw = slot * 0.62
    zero = Y(0.0)
    light = tuple(int(c + (255 - c) * 0.55) for c in color)
    for i, v in enumerate(vals):
        bx = px + i * slot + (slot - bw) / 2
        top_, h_ = (Y(v), zero - Y(v)) if v >= 0 else (zero, Y(v) - zero)
        if h_ > 0.1:
            pdf.rect(bx, top_, bw, h_, fill=color if i == sel_i else light)
        pdf.text(px + i * slot + slot / 2, py + ph + 10, labels[i], 6.5, color=GREY, align="c")
    if sel_i is not None:
        lab = (sel_fmt or fmt_y)(vals[sel_i])
        lw_ = tw(lab, 8, True) + 8
        cx = px + sel_i * slot + slot / 2
        by = Y(max(vals[sel_i], 0.0)) - 17
        bx = min(max(cx - lw_ / 2, px), px + pw - lw_)
        pdf.rect(bx, max(by, py + 1), lw_, 13, fill=color)
        pdf.text(bx + lw_ / 2, max(by, py + 1) + 9.8, lab, 8, True, (255, 255, 255), "c")
    pdf.line(px, zero, px + pw, zero, GREY, 0.6)
    pdf.text(px + pw / 2, y + h - 3, "return period (years)", 7, color=GREY, align="c")


def notes_block(pdf, y, notes, title="UNDERWRITER NOTES", max_lines=22):
    """A boxed block of wrapped text; returns the y below it."""
    lines = []
    for para in str(notes).replace("\r", "").split("\n"):
        lines.extend(wrap(para, 9, CW - 24) if para.strip() else [""])
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + ["... (notes continue in the app)"]
    h = 24 + 11.5 * len(lines)
    pdf.rect(MX, y, CW, h, fill=(255, 251, 240), stroke=(226, 205, 150), lw=0.5)
    pdf.rect(MX, y, 4, h, fill=ORANGE)
    pdf.text(MX + 14, y + 14, title, 7.5, True, GREY)
    for i, ln in enumerate(lines):
        pdf.text(MX + 14, y + 27 + i * 11.5, ln, 9)
    return y + h + 12


def pct_axis(v) -> str:
    a = abs(v) * 100
    if a == 0:
        return "0%"
    return ("%.0f%%" if a >= 10 else "%.1f%%" if a >= 1 else "%.2f%%") % (v * 100)


def pct_ticks(vals):
    """(constant, tick list) for a symmetric-log % axis."""
    pos = [abs(v) for v in vals if abs(v) > 0]
    c = 10 ** math.floor(math.log10(min(pos))) if pos else 1e-4
    hi = max(abs(v) for v in vals) if vals else 1.0
    cand = [0.0] + [round(m * 10.0 ** e, 9) for e in range(-6, 1) for m in (1, 3)]
    ticks = [t for t in cand if t <= hi * 3 and (t >= c * 0.99 or t == 0)]
    return c, (ticks if len(ticks) >= 3 else nice_ticks(0, hi, 4))


def card(pdf, x, y, w, h, label, value, sub, color):
    pdf.rect(x, y, w, h, fill=LGREY, stroke=MGREY, lw=0.5)
    pdf.rect(x, y, 5, h, fill=color)
    pdf.text(x + 16, y + 17, label.upper(), 7.5, True, GREY)
    pdf.text(x + 16, y + 48, value, 28, True, color if color != BLUE else DARK)
    for i, ln in enumerate(wrap(sub, 8, w - 28)[:2]):
        pdf.text(x + 16, y + 63 + i * 10, ln, 8, color=GREY)


def cat_block(title, rows, total_tiv, compact, tier_fn=None, first="Category"):
    if not rows:
        return {"title": title, "headers": [first, "Locs", "TIV", "% TIV"], "rows": [["No data", "", "", ""]],
                "fracs": [.43, .15, .25, .17], "aligns": ["l", "r", "r", "r"]}
    tc = sum(r[1] for r in rows)
    tt = sum(_n(r[2]) for r in rows)
    denom = total_tiv or tt or 1.0
    shown = [r for r in rows if r[1]] or rows
    body = [[str(l), "{:,}".format(int(c)), fm(t, compact), "%.1f%%" % (_n(t) / denom * 100)] for l, c, t in shown]
    body.append(["Total", "{:,}".format(int(tc)), fm(tt, compact), "%.1f%%" % (tt / denom * 100)])
    tiers = ([tier_fn(r[0]) for r in shown] + [None]) if tier_fn else None
    return {"title": title, "headers": [first, "Locs", "TIV", "% TIV"], "rows": body, "fracs": [.43, .15, .25, .17],
            "aligns": ["l", "r", "r", "r"], "total": True, "tiers": tiers}


def _flood_key(x):
    s = str(x[0])
    n = to_num(s)
    if n is not None:
        return (0, n, "")
    return (2 if s.strip().lower() in ("unmapped", "unknown", "n/a", "error", "not looked up") else 1, 0, s.lower())


# ---------------------------------------------------------------------------------------------------------------
# the report
# ---------------------------------------------------------------------------------------------------------------
def _report_body(pdf, fl, state, persp, ept, rp, mode, compact, edm_name, show_notes=True):
    """One layer's pages, starting on the current (empty) page."""
    bundle, qd = state["bundle"], state["quote_data"]
    mi = bundle.get("mi")
    cur = qd.get("currencyCode") or "USD"
    layer = state.get("layer", "")
    stamp = state.get("pulled_at") or datetime.now().strftime("%d %b %Y %H:%M")
    k = RP_LIST.index(rp) if rp in RP_LIST else RP_LIST.index(TARGET_RP)
    rp = RP_LIST[k]

    # ---- header band -------------------------------------------------------------------------------------
    pdf.rect(0, 0, PW, 64, fill=NAVY)
    pdf.text(MX, 30, "Quote results - layer %s" % layer, 18, True, (255, 255, 255))
    sub = " | ".join(x for x in (qd.get("peril"), cur, edm_name, stamp) if x)
    pdf.text(MX, 48, sub, 8.5, color=(200, 214, 230))
    pdf.text(PW - MX, 30, "%s | %s | 1 in %s" % (persp, ept, "{:,}".format(rp)), 9, True, (255, 255, 255), "r")
    fl.y = 80

    q = _ep(qd, persp, ept) or [0.0] * len(RP_LIST)
    qpp = _stat(qd, persp)[0]
    p = g = None
    if mi:
        p, g = _ep(mi["portfolio"], persp, ept), _ep(mi["grouped"], persp, ept)
    have_mi = bool(mi and p and g)

    cw2 = (CW - 14) / 2
    if have_mi:
        marg = [gi - pi for gi, pi in zip(g, p)]
        imp = [m / pi if pi else 0.0 for m, pi in zip(marg, p)]
        m, ip = marg[k], imp[k]
        ppp, gpp = _stat(mi["portfolio"], persp)[0], _stat(mi["grouped"], persp)[0]
        card(pdf, MX, fl.y, cw2, 76, "Quote AAL", fm(qpp, compact), "average annual loss of this quote on its own (%s)" % persp, BLUE)
        if mode == "usd":
            val, sb = fm(m, compact), "%s on the in-force 1-in-%s %s loss" % (pc(ip, 4, True), "{:,}".format(rp), ept)
        else:
            val, sb = pc(ip, 4, True), "%s %s added to the in-force 1-in-%s %s loss" % (cur, fm(m, compact), "{:,}".format(rp), ept)
        card(pdf, MX + cw2 + 14, fl.y, cw2, 76, "Marginal impact - 1 in %s %s" % ("{:,}".format(rp), ept), val, sb,
             RED if m > 0 else GREEN)
        fl.y += 88
        say = ("Writing this quote adds %s %s a year in expected loss (AAL) and %s %s to the 1-in-%s %s loss (%s of the in-force)."
               % (cur, fm(qpp, compact), cur, fm(m, compact), "{:,}".format(rp), ept, pc(ip, 4, True)))
        pdf.rect(MX, fl.y, CW, 8 + 11 * len(wrap(say, 9.5, CW - 20)), fill=(232, 240, 250))
        for i, ln in enumerate(wrap(say, 9.5, CW - 20)):
            pdf.text(MX + 10, fl.y + 12 + i * 11, ln, 9.5)
        fl.y += 18 + 11 * len(wrap(say, 9.5, CW - 20))
        stats = [("In-force 1 in %s" % "{:,}".format(rp), fm(p[k], compact)), ("With this quote", fm(g[k], compact)),
                 ("In-force AAL", "%s -> %s" % (fm(ppp, compact), fm(gpp, compact)))]
        locs = bundle.get("locations") or []
        if locs:
            stats.append(("Locations / TIV", "%s / %s" % ("{:,}".format(len(locs)), fm(sum(_n(d.get("Location TIV")) for d in locs), True))))
        sw = CW / len(stats)
        for i, (a, b) in enumerate(stats):
            pdf.text(MX + i * sw, fl.y + 8, a.upper(), 6.8, True, GREY)
            pdf.text(MX + i * sw, fl.y + 22, b, 11, True)
        fl.y += 36

        cw = (CW - 16) / 2
        order = sorted(range(len(RP_LIST)), key=lambda i: RP_LIST[i])
        xs = [RP_LIST[i] for i in order]
        si = xs.index(rp)
        yp = [imp[i] for i in order]
        lbl = [("%dk" % (x_ // 1000)) if x_ >= 1000 else str(x_) for x_ in xs]
        bar_chart(pdf, MX, fl.y, cw, 176, "Added to the in-force loss - % of in-force", lbl, yp, pct_axis, si, ORANGE,
                  "%s | %s" % (persp, ept), sel_fmt=lambda v: pc(v, 4, True))
        bar_chart(pdf, MX + cw + 16, fl.y, cw, 176, "Added to the in-force loss - %s" % cur, lbl, [marg[i] for i in order],
                  lambda v: fm(v, True), si, RED, "%s | %s" % (persp, ept), sel_fmt=lambda v: fm(v, compact))
        fl.y += 188

        rows = [["1 in {:,}".format(r_), fm(p[i], compact), fm(q[i], compact), fm(g[i], compact), fm(marg[i], compact),
                 pc(imp[i], 4, True)] for i, r_ in enumerate(RP_LIST)]
        h = table_h(rows)
        fl.ensure(h + 70)
        fl.y += table(pdf, MX, fl.y, CW, "%s loss by return period (%s, %s)" % (ept, persp, cur),
                      ["Return period", "In-force", "Quote", "Portfolio + Quote", "Marginal impact", "Impact %"], rows,
                      [.17, .16, .15, .20, .16, .16], ["l", "r", "r", "r", "r", "r"], hl=k) + 14
        sp, sq, sg = _stat(mi["portfolio"], persp), _stat(qd, persp), _stat(mi["grouped"], persp)
        srows = []
        for j, lab in enumerate(("Pure premium (AAL)", "Std dev", "CV")):
            f = (lambda v: fm(v, compact)) if j < 2 else (lambda v: "-" if v is None else "%.2f" % v)
            d = (sg[j] - sp[j]) if (sg[j] is not None and sp[j] is not None) else None
            srows.append([lab, f(sp[j]), f(sq[j]), f(sg[j]), f(d)])
        fl.ensure(table_h(srows) + 6)
        fl.y += table(pdf, MX, fl.y, CW, "Statistics (%s)" % persp, ["Measure", "In-force", "Quote", "Portfolio + Quote", "Marginal"],
                      srows, [.28, .18, .18, .22, .14], ["l", "r", "r", "r", "r"]) + 10
    else:
        card(pdf, MX, fl.y, cw2, 76, "Quote AAL", fm(qpp, compact), "average annual loss of this quote on its own (%s)" % persp, BLUE)
        card(pdf, MX + cw2 + 14, fl.y, cw2, 76, "Quote - 1 in %s %s" % ("{:,}".format(rp), ept), fm(q[k], compact),
             "standalone (marginal impact was not run)", ORANGE)
        fl.y += 90
        order = sorted(range(len(RP_LIST)), key=lambda i: RP_LIST[i])
        line_chart(pdf, MX, fl.y, CW, 190, "Quote %s curve - %s" % (ept, cur), [RP_LIST[i] for i in order], [q[i] for i in order],
                   lambda v: fm(v, True), [RP_LIST[i] for i in order].index(rp), BLUE)
        fl.y += 204

    if show_notes and (state.get("uw_notes") or "").strip():
        nl = sum(max(1, len(wrap(p_, 9, CW - 24))) for p_ in str(state["uw_notes"]).split("\n"))
        fl.ensure(min(nl, 22) * 11.5 + 50)
        fl.y = notes_block(pdf, fl.y, state["uw_notes"])

    locs = bundle.get("locations") or []

    # ---- exposure ----------------------------------------------------------------------------------------
    pdf.new_page()
    fl.y = TOP
    fl.banner("Exposure", "%s locations" % "{:,}".format(len(locs)))
    if not locs:
        fl.note("Locations were not pulled for this run.")
    else:
        tiv = sum(_n(d.get("Location TIV")) for d in locs)
        big = max(locs, key=lambda d: _n(d.get("Location TIV")))
        kp = [("Total TIV", fm(tiv, compact)), ("Locations", "{:,}".format(len(locs))), ("Average TIV", fm(tiv / len(locs), compact)),
              ("Largest location", fm(big.get("Location TIV"), compact))]
        sw = CW / 4
        for i, (a, b) in enumerate(kp):
            pdf.rect(MX + i * sw + 2, fl.y, sw - 6, 44, fill=LGREY, stroke=MGREY, lw=0.4)
            pdf.text(MX + i * sw + 10, fl.y + 14, a.upper(), 7, True, GREY)
            pdf.text(MX + i * sw + 10, fl.y + 34, b, 15, True)
        fl.y += 58
        top = lambda hdr: top_data(_category_rows(locs, hdr))[0]
        grid(fl, [
            cat_block("Geocode resolution", breakdown_data(_category_rows(locs, "Geocoding Resolution"), RESOLUTION_ORDER)[0], tiv, compact),
            cat_block("Top 5 county by TIV", top("Admin2"), tiv, compact),
            cat_block("Top 5 CRESTA by TIV", top("CRESTA"), tiv, compact),
            cat_block("Top 5 occupancy", top("Occupancy Name"), tiv, compact),
            cat_block("Top 5 construction", top("Construction Name"), tiv, compact),
            cat_block("Stories", breakdown_data(_stories_rows(locs), STORIES_ORDER)[0], tiv, compact),
            cat_block("Year built", breakdown_data(_category_rows(locs, "Year Built Band"), YEAR_ORDER)[0], tiv, compact)])

    # ---- EQ hazard ---------------------------------------------------------------------------------------
    pdf.new_page()
    fl.y = TOP
    fl.banner("EQ hazard", "TIV by hazard level")
    if not locs or not any(d.get("soilDescription") not in (None, "") for d in locs):
        fl.note("Hazard lookups were not run (or returned nothing) for this run.")
    else:
        tiv = sum(_n(d.get("Location TIV")) for d in locs)
        hz = lambda hdr, order, kind: breakdown_data(_category_rows(locs, hdr), order, True)[0]
        grid(fl, [
            cat_block("Liquefaction", hz("liquefactionDescription", HAZ_LEVEL_ORDER, "haz"), tiv, compact, lambda x: hazard_tier(x, "haz"), "Level"),
            cat_block("Landslide", hz("landslideDescription", HAZ_LEVEL_ORDER, "haz"), tiv, compact, lambda x: hazard_tier(x, "haz"), "Level"),
            cat_block("Soil description", hz("soilDescription", SOIL_ORDER, "soil"), tiv, compact, lambda x: hazard_tier(x, "soil"), "Soil"),
            cat_block("Shaking intensity (MMI, 100-yr)", hz("MMI_Description", MMI_ORDER, "mmi"), tiv, compact, None, "Intensity")])
        fl.banner("Flood (reference)", "FEMA zone, risk score, depth band")
        spec = [("FEMA flood zone", "floodZone", "Zone"), ("Flood score - overall", "floodScoreOverall", "Score"),
                ("Flood score - 1 in 100", "floodScore100yr", "Score"), ("Flood score - 1 in 250", "floodScore250yr", "Score"),
                ("Flood score - 1 in 500", "floodScore500yr", "Score"), ("Depth - 1 in 100, undefended", "floodDepthUndef100yr", "Band"),
                ("Depth - 1 in 100, defended", "floodDepthDef100yr", "Band"), ("Depth - 1 in 500, undefended", "floodDepthUndef500yr", "Band"),
                ("Depth - 1 in 500, defended", "floodDepthDef500yr", "Band")]
        grid(fl, [cat_block(t, sorted(_category_rows(locs, h_), key=_flood_key), tiv, compact, None, f_) for t, h_, f_ in spec])

    # ---- top locations + RDS -----------------------------------------------------------------------------
    blocks = bundle.get("toploc_blocks") or []
    if blocks and blocks[0][1] and blocks[0][1][0][2] is not None:
        pdf.new_page()
        fl.y = TOP
        fl.banner("Top locations by AAL", "gross perspective")
        for lay, rows in blocks:
            body = []
            for r in rows:
                yr = to_num(r[12])
                body.append([str(r[2]), (r[4] or "Location %s" % r[5]), r[6] or "", r[7] or "", "Unknown" if yr in (None, 9999.0) else str(int(yr)),
                             fm(r[15], compact), fm(r[16], compact), fm(r[17], compact)])
            fl.ensure(table_h(body) + 10)
            fl.y += table(pdf, MX, fl.y, CW, "Layer %s" % lay, ["#", "Location", "Address", "City", "Year", "TIV", "AAL", "Std dev"], body,
                          [.04, .17, .27, .15, .07, .10, .10, .10], ["l", "l", "l", "l", "r", "r", "r", "r"], size=7.5) + 14
    vals = (bundle.get("rds_cols") or {}).get("%s_GR" % layer, {})
    rds = [[nm, fm(vals.get(eid, 0.0), compact) if vals.get(eid, 0.0) else "-"] for eid, nm in EVENT_MAP.items()]
    fl.ensure(table_h(rds) + 40)
    if fl.y > TOP + 40 or not blocks:
        fl.banner("Realistic disaster scenarios (RDS)", "gross loss")
    fl.y += table(pdf, MX, fl.y, CW * 0.6, "", ["Event", "Loss (%s)" % cur], rds, [.65, .35], ["l", "r"]) + 10



def build_report_pdf(state, persp="GR", ept="OEP", rp=TARGET_RP, mode="pct", compact=True, edm_name="") -> bytes:
    layer = state.get("layer", "")
    pdf = Pdf("Quote results - layer %s" % layer)
    fl = Flow(pdf)
    _report_body(pdf, fl, state, persp, ept, rp, mode, compact, edm_name)
    return pdf.output("Quote results - layer %s - generated %s" % (layer, datetime.now().strftime("%d %b %Y %H:%M")))


def layer_numbers(state, persp="GR", ept="OEP", rp=TARGET_RP) -> dict:
    """The headline numbers of one layer's results (used by the summary table, on screen and in the PDF)."""
    qd, mi = state["quote_data"], (state["bundle"] or {}).get("mi")
    k = RP_LIST.index(rp) if rp in RP_LIST else RP_LIST.index(TARGET_RP)
    out = {"aal": _stat(qd, persp)[0], "quote_rp": None, "inforce": None, "grouped": None, "marginal": None, "impact": None,
           "cur": qd.get("currencyCode") or "USD"}
    q = _ep(qd, persp, ept)
    out["quote_rp"] = q[k] if q else None
    if mi:
        p, g = _ep(mi["portfolio"], persp, ept), _ep(mi["grouped"], persp, ept)
        if p and g:
            out["inforce"], out["grouped"] = p[k], g[k]
            out["marginal"] = g[k] - p[k]
            out["impact"] = (g[k] - p[k]) / p[k] if p[k] else None
    return out


def build_multi_report_pdf(items, persp="GR", ept="OEP", rp=TARGET_RP, mode="pct", compact=True, edm_name="",
                           notes="", terms=None, title="Quote results - all layers") -> bytes:
    """One PDF for every layer: a summary page (layer comparison + underwriter notes), then each layer's pages.
    items = [(layer name, results state)]; terms = {layer name: {'limit', 'attachment', 'premium'}}."""
    terms = terms or {}
    pdf = Pdf(title)
    fl = Flow(pdf)
    cur = ((items[0][1].get("quote_data") or {}).get("currencyCode") or "USD") if items else "USD"
    pdf.rect(0, 0, PW, 64, fill=NAVY)
    pdf.text(MX, 30, title, 18, True, (255, 255, 255))
    pdf.text(MX, 48, " | ".join(x for x in (edm_name, cur, datetime.now().strftime("%d %b %Y %H:%M")) if x), 8.5, color=(200, 214, 230))
    pdf.text(PW - MX, 30, "%s | %s | 1 in %s" % (persp, ept, "{:,}".format(rp)), 9, True, (255, 255, 255), "r")
    fl.y = 80
    if (notes or "").strip():
        fl.y = notes_block(pdf, fl.y, notes)
    rows = []
    for nm, stt in items:
        n = layer_numbers(stt, persp, ept, rp)
        t = terms.get(nm, {})
        rows.append([nm, fm(t.get("limit"), compact) if t.get("limit") else "-", fm(t.get("attachment"), compact) if t.get("attachment") else "-",
                     fm(t.get("premium"), compact) if t.get("premium") else "-", fm(n["aal"], compact),
                     fm(n["inforce"], compact) if n["inforce"] is not None else "-",
                     fm(n["marginal"], compact) if n["marginal"] is not None else "-",
                     pc(n["impact"], 4, True) if n["impact"] is not None else "-"])
    fl.ensure(table_h(rows) + 40)
    fl.y += table(pdf, MX, fl.y, CW, "Layers - %s, 1 in %s %s" % (persp, "{:,}".format(rp), ept),
                  ["Layer", "Limit", "Attachment", "Premium", "AAL", "In-force", "Marginal impact", "Impact %"], rows,
                  [.12, .12, .13, .12, .13, .13, .14, .11], ["l", "r", "r", "r", "r", "r", "r", "r"]) + 12
    fl.note("Each layer is a separate quote analysis on the same locations, compared against the same in-force portfolio. "
            "The pages that follow show each layer in full.")
    for nm, stt in items:
        pdf.new_page()
        fl.y = TOP
        _report_body(pdf, fl, stt, persp, ept, rp, mode, compact, edm_name, show_notes=False)
    return pdf.output("%s - generated %s" % (title, datetime.now().strftime("%d %b %Y %H:%M")))
