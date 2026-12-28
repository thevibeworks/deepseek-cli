#!/usr/bin/env python3
"""Build the deepseek-cli site.

Ten pages that share a head, a header and a footer. Writing those by hand
ten times is how a canonical URL ends up pointing at the wrong page and
nobody notices for a year, so the shared parts live here once and the
pages carry only their own content.

    python3 site/build.py           # write the HTML
    python3 site/build.py --check   # fail if the committed HTML is stale

Stdlib only, no build step for anyone who just wants to read the site.
"""

from __future__ import annotations

import argparse
import datetime
import html
import pathlib
import re
import subprocess
import sys


def _now():
    """Build time, UTC. Only ever used to answer "is the flip behind us",
    a question whose answer never goes back to no — so the generated HTML
    stays reproducible for --check."""
    return datetime.datetime.now(datetime.timezone.utc)

SITE = "https://thevibeworks.github.io/deepseek-cli"
REPO = "https://github.com/thevibeworks/deepseek-cli"
DOCS = "https://api-docs.deepseek.com"
OG_IMAGE = f"{SITE}/og.png"
ROOT = pathlib.Path(__file__).resolve().parent


def _release() -> str:
    """The release the masthead shows, read from git at build time.

    Asking git rather than hardcoding it means the figure cannot rot
    silently: the moment a new tag lands, `--check` fails until the HTML
    is rebuilt. The constant below is only for building outside a git
    checkout, where there is no tag to ask for.
    """
    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            capture_output=True, text=True, cwd=ROOT, timeout=10,
        )
        tag = out.stdout.strip()
        if out.returncode == 0 and tag:
            return tag
    except OSError:
        pass
    return "v0.5.0"


RELEASE = _release()

# Cloudflare Turnstile sitekey for the playground's enrol step. Empty
# means the widget does not exist: no third-party script, no container,
# and playground.js takes its no-op path. Set it (and give the gateway
# the matching DSGATE_TURNSTILE_SECRET) to require the browser check on
# top of the proof-of-work for browser enrolments. The sitekey is
# public by design; the secret never appears in this repository.
TURNSTILE_SITEKEY = ""

# Every page, in reading order. The order drives the nav, the pager links
# and the sitemap, so there is exactly one list to keep correct.
NAV = [
    ("", "overview"),
    ("install/", "install"),
    ("commands/", "commands"),
    ("formats/", "formats"),
    ("cost/", "cost"),
    ("pricing/", "pricing"),
    ("bench/", "bench"),
    ("news/", "news"),
    ("agents/", "agents"),
    ("playground/", "playground"),
]

# The time-of-day price schedule the /pricing/ page is driven by: one row
# per period, boundaries in minutes of the UTC day (upstream defines the
# windows in UTC, not Beijing), a multiplier on that era's base card, and
# the instant the row takes effect. Keep the list chronological: among
# windowless rows the latest effective one is the base era, and a
# windowed row shadows its era's base inside its window.
#
# Verified against https://api-docs.deepseek.com/quick_start/pricing on
# 2026-08-13 (mirrored in the CLI's embedded docs corpus): the flat card
# of 2026-08-02 applies until 16:00 UTC on 2026-08-16, when DeepSeek
# moves to peak/off-peak billing on a new base card with off-peak at
# half the peak rate and peak hours 01:00-04:00 and 06:00-10:00 UTC.
# The visible schedule table, the "right now" strip and the JSON that
# pricing.js reads are all rendered from this one list, and
# pricing.test.js pins the period arithmetic against it. The same
# schedule lives in internal/deepseek/pricing.go for the CLI's
# estimates and `deepseek pricing`.
REPRICE_AT = "2026-08-16T16:00:00Z"

# A row may also carry `days`, the Beijing weekdays it applies on (0 is
# Sunday, as getUTCDay numbers them). That is how the weekend rule of
# 2026-08-22 is expressed: the new era repeats the same two windows but
# restricted to Mon-Fri, so on a Beijing Saturday or Sunday no windowed
# row matches and the era's windowless off-peak row answers all day.
#
# The weekday is read on the vendor's clock because that is how DeepSeek
# published it -- "Saturdays and Sundays, Beijing Time" -- which also puts
# the turnover at 16:00 UTC rather than midnight UTC. DeepSeek announced
# this only in the pricing-page footnote and only until it took effect;
# the live page now carries just the settled rule, so the announcement
# survives at
# https://web.archive.org/web/20260822141620/https://api-docs.deepseek.com/quick_start/pricing/
WEEKEND_OFFPEAK_AT = "2026-08-22T16:00:00Z"
WEEKDAYS = [1, 2, 3, 4, 5]


def holidays():
    """The Chinese public holidays that bill off-peak all day.

    Read from the CLI's table, where the sources are, rather than typed
    here. The current era's peak rows carry it as `except`: [first, last]
    Beijing dates on which the row does not apply. The rule began after
    the weekend era did, but the table starts at the first holiday under
    it, so it needs no era of its own.
    """
    src = (ROOT.parent / "internal" / "deepseek" / "pricing.go").read_text()
    block = re.search(r"var Holidays = \[\]\[2\]string\{\n(.*?)\n\}", src, re.S)
    rows = re.findall(
        r'\{"([0-9-]{10})", "([0-9-]{10})"\}, // (.+)', block.group(1) if block else "")
    if not rows:
        raise SystemExit("schedule: internal/deepseek/pricing.go no longer has a Holidays table")
    return rows


HOLIDAYS = [[first, last] for first, last, _ in holidays()]

PRICE_SCHEDULE = [
    dict(label="flat", start=None, end=None, multiplier=1.0,
         effective="2026-08-02T00:00:00Z"),
    dict(label="off-peak", start=None, end=None, multiplier=1.0,
         effective=REPRICE_AT),
    dict(label="peak", start=60, end=240, multiplier=2.0,
         effective=REPRICE_AT),
    dict(label="peak", start=360, end=600, multiplier=2.0,
         effective=REPRICE_AT),
    dict(label="off-peak", start=None, end=None, multiplier=1.0,
         effective=WEEKEND_OFFPEAK_AT),
    dict(label="peak", start=60, end=240, multiplier=2.0, days=WEEKDAYS,
         holidays=HOLIDAYS, effective=WEEKEND_OFFPEAK_AT),
    dict(label="peak", start=360, end=600, multiplier=2.0, days=WEEKDAYS,
         holidays=HOLIDAYS, effective=WEEKEND_OFFPEAK_AT),
]


def _fmt_minutes(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def price_schedule_json():
    """The schedule as compact JSON, embedded in the page for pricing.js."""
    rows = []
    for r in PRICE_SCHEDULE:
        start = "null" if r["start"] is None else str(r["start"])
        end = "null" if r["end"] is None else str(r["end"])
        days = "" if r.get("days") is None else (
            ',"days":[%s]' % ",".join(str(d) for d in r["days"]))
        if r.get("holidays"):
            days += ',"except":[%s]' % ",".join(
                '["%s","%s"]' % (first, last) for first, last in r["holidays"])
        rows.append(
            '{"label":%s,"start":%s,"end":%s,"multiplier":%s%s,"effective":%s}'
            % (jstr(r["label"]), start, end, repr(r["multiplier"]), days,
               jstr(r["effective"]))
        )
    return "[" + ",".join(rows) + "]"


def price_schedule_rows():
    """The schedule as visible table rows, same data as the JSON."""
    out = []
    for r in PRICE_SCHEDULE:
        if r["start"] is None:
            # A windowless row is the era's base; it reads "all other
            # hours" when windowed rows share its effective instant.
            windowed_peers = any(
                p["start"] is not None and p["effective"] == r["effective"]
                for p in PRICE_SCHEDULE
            )
            window = "all other hours" if windowed_peers else "all hours"
        else:
            window = f"{_fmt_minutes(r['start'])}&ndash;{_fmt_minutes(r['end'])} UTC"
        days = "every day" if r.get("days") is None else "Mon&ndash;Fri"
        if r.get("holidays"):
            days += ", except Chinese public holidays"
        eff = r["effective"].replace("T", " ").replace(":00Z", " UTC")
        out.append(
            f"<tr><td>{r['label']}</td><td>{window}</td><td>{days}</td>"
            f"<td class=\"num\">{r['multiplier']:g}&times;</td>"
            f"<td>{eff}</td></tr>"
        )
    return "\n".join(out)


def holiday_rows(year):
    """One year of the holiday table, as visible rows."""
    out = []
    for first, last, name in holidays():
        if not first.startswith(year):
            continue
        dates = first if first == last else f"{first} to {last}"
        out.append(f"<tr><td>{name}</td><td>{dates}</td></tr>")
    return "\n".join(out)


def price_now_verdict():
    """The strip's no-JavaScript answer, derived from the same schedule.

    Phrased against the era the build lands in, and only ever forwards:
    once the flip is behind us it stays behind us, so this copy cannot go
    stale the way "from <date>" wording did the morning after.

    Every fact in both sentences -- the instant, the windows, and which
    days they apply on -- is read off PRICE_SCHEDULE. The weekend era of
    2026-08-22 is why: it repointed eras[-1] at a new instant while the
    not-yet-live branch went on saying "every hour bills at the flat card",
    which had been true of the previous last era and was not true of this
    one. Prose that names a fact the table also holds is prose that will
    drift; derive it or do not write it.
    """
    eras = sorted({r["effective"] for r in PRICE_SCHEDULE})
    if len(eras) == 1:
        return (
            "<strong>Flat pricing, at every hour.</strong> No time-of-day "
            "tiers are in effect, and the card below is the price."
        )
    latest = eras[-1]
    flip = latest.replace("T", " ").replace(":00Z", " UTC")
    # Deduped: successive eras repeat the same two windows -- the weekend
    # era changes which days they apply on, not which hours -- and without
    # this the sentence lists each window once per era.
    spans = []
    for r in PRICE_SCHEDULE:
        if r["start"] is None:
            continue
        span = f"{_fmt_minutes(r['start'])}&ndash;{_fmt_minutes(r['end'])}"
        if span not in spans:
            spans.append(span)
    windows = " and ".join(spans)
    # Which days the newest era's peak rows apply on, and therefore what
    # "every other hour" has to say to stay true.
    peak_days = {
        tuple(r["days"]) if r.get("days") else None
        for r in PRICE_SCHEDULE
        if r["effective"] == latest and r["start"] is not None
    }
    weekdays_only = peak_days == {tuple(WEEKDAYS)}
    when = "UTC, Monday to Friday" if weekdays_only else "UTC, every day"
    rest = (
        "every other hour, the whole weekend and every Chinese public "
        "holiday are off-peak"
        if weekdays_only
        else "every other hour is off-peak"
    )
    strip = (
        " With JavaScript on, this strip reads your clock and names the "
        "period you are in right now."
    )
    live = _now() >= datetime.datetime.strptime(
        latest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    if live:
        return (
            "<strong>Time-of-day billing is live.</strong> Peak hours are "
            f"{windows} {when}, at twice the off-peak rate; {rest}."
            + strip
        )
    return (
        f"<strong>The schedule below changes at {flip}.</strong> From that "
        f"instant peak hours are {windows} {when}, at twice the off-peak "
        f"rate, and {rest}." + strip
    )

# Theme. The default is whatever the OS says; the toggle overrides it and
# persists the override. Two scripts, and the split matters:
#
# THEME_INIT runs in <head>, before the first paint, so a reader who chose
# light does not get a black flash on every navigation. It must therefore
# be inline and tiny – an external file would be a blocking round trip.
# It touches only documentElement, which exists by then.
#
# THEME_TOGGLE runs at the end of <body>, where the button exists. It also
# unhides the button: a control that does nothing without JS should not
# take up space when there is none.
#
# localStorage throws in Safari's private mode rather than returning null,
# so both are wrapped. A thrown init script would leave the page unstyled.
THEME_INIT = (
    "try{var t=localStorage.getItem('theme');"
    "if(t==='dark'||t==='light')document.documentElement.dataset.theme=t}catch(e){}"
)

THEME_TOGGLE = """
(function () {
  var b = document.getElementById('theme-toggle');
  if (!b) return;
  var order = ['auto', 'light', 'dark'];
  var read = function () {
    try { return localStorage.getItem('theme') || 'auto'; } catch (e) { return 'auto'; }
  };
  var paint = function (v) {
    if (v === 'auto') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = v;
    b.querySelector('.val').textContent = v;
    // The button reads "theme: dark" to a screen reader, and announcing
    // the change is the whole feedback – the visual change is silent.
    b.setAttribute('aria-label', 'Theme: ' + v + '. Click to change.');
  };
  b.hidden = false;
  paint(read());
  b.addEventListener('click', function () {
    var next = order[(order.indexOf(read()) + 1) % order.length];
    try { localStorage.setItem('theme', next); } catch (e) {}
    paint(next);
  });
})();
""".strip()


def head(*, slug, title, description, keywords, jsonld, crumb_title,
         band_sea=False):
    """The <head> for one page: canonical, social cards, structured data."""
    url = f"{SITE}/{slug}" if slug else f"{SITE}/"
    depth = slug.count("/") if slug else 0
    root = "../" * depth if depth else ""

    breadcrumb = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            f'{{"@type":"ListItem","position":1,"name":"deepseek-cli","item":"{SITE}/"}}'
        ],
    }
    crumbs = [
        '{"@type":"ListItem","position":1,"name":"deepseek-cli","item":"%s/"}' % SITE
    ]
    if slug:
        crumbs.append(
            '{"@type":"ListItem","position":2,"name":"%s","item":"%s"}'
            % (html.escape(crumb_title), url)
        )

    # Every page gets the fixed full-viewport sea behind it, except a page
    # that asks for the band: the 404 carries its sea as a strip under the
    # masthead, so the whale rides the header rule like a horizon and the
    # wayfinding links below it keep their contrast.
    # The depth gauge rides with the fixed sea and only with it. It reads
    # how far down the water column you have scrolled, and a band page has
    # no column to descend -- a gauge there would be an instrument wired to
    # nothing. waves.js treats it as optional for the same reason.
    sea_fixed = (
        ""
        if band_sea
        else '<div class="sea" data-ocean></div>\n'
        '<div class="gauge" data-depth-gauge aria-hidden="true">'
        '<span class="gauge-rail"><span class="gauge-fill"></span></span>'
        '<span class="gauge-read">0 m</span></div>\n'
    )
    sea_band = '<div class="sea sea-band" data-ocean="band"></div>' if band_sea else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<meta name="keywords" content="{html.escape(keywords)}">
<meta name="author" content="thevibeworks">
<meta name="theme-color" content="#fbfaf7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="deepseek-cli">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{OG_IMAGE}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="deepseek-cli: the whole DeepSeek API from the terminal">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{html.escape(title)}">
<meta name="twitter:description" content="{html.escape(description)}">
<meta name="twitter:image" content="{OG_IMAGE}">
<link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{root}style.css">
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@300;400;700&display=swap" rel="stylesheet">
<script>{THEME_INIT}</script>
<script type="application/ld+json">
{jsonld}
</script>
<script type="application/ld+json">
{{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[{",".join(crumbs)}]}}
</script>
</head>
<body>
{sea_fixed}<a class="skip" href="#main">skip to content</a>
<header class="masthead">
  <div class="wrap">
    <a class="brand" href="{root or './'}">
      <span class="caret">&gt;</span><svg class="mark" viewBox="0 0 63.1196 46.4033" width="23" height="17" aria-hidden="true"><path d="M62.4575 3.89441C61.7888 3.56726 61.501 4.1908 61.1101 4.50769C60.9763 4.60999 60.863 4.7428 60.75 4.86548C59.7727 5.9082 58.6311 6.59302 57.1394 6.51123C54.9587 6.38855 53.0969 7.07349 51.4512 8.73975C51.1013 6.68506 49.939 5.45837 48.1699 4.67126C47.2441 4.26233 46.3081 3.85352 45.6599 2.96411C45.2073 2.33032 45.084 1.625 44.8577 0.929932C44.7136 0.510864 44.5696 0.081543 44.0862 0.0098877C43.5615 -0.0718994 43.3557 0.367676 43.1501 0.735718C42.3271 2.2384 42.0083 3.89441 42.0391 5.5708C42.1111 9.34277 43.7056 12.3481 46.8738 14.4846C47.2336 14.73 47.3264 14.9753 47.2131 15.333C46.9971 16.0691 46.74 16.7847 46.5137 17.5206C46.3696 17.9908 46.1538 18.093 45.6497 17.8887C43.9114 17.1628 42.4094 16.0895 41.0825 14.7913C38.8298 12.6139 36.7932 10.2117 34.2524 8.33081C33.6558 7.89124 33.0593 7.48242 32.4421 7.09399C29.8499 4.57922 32.7815 2.5144 33.4604 2.26904C34.1702 2.01343 33.7073 1.1344 31.4133 1.14465C29.1196 1.15479 27.0212 1.92151 24.3467 2.94373C23.9558 3.09705 23.5444 3.20947 23.1226 3.30151C20.6951 2.84143 18.1748 2.73926 15.5415 3.03577C10.5835 3.58777 6.62329 5.92859 3.7124 9.92554C0.215088 14.73 -0.60791 20.1886 0.400146 25.8824C1.45972 31.8828 4.5249 36.8508 9.23608 40.7354C14.1221 44.7629 19.7488 46.7357 26.1675 46.3575C30.0659 46.1327 34.4067 45.6113 39.303 41.4713C40.5374 42.0847 41.8335 42.33 43.9834 42.514C45.6394 42.6674 47.2336 42.4323 48.468 42.1766C50.4019 41.7678 50.2683 39.9789 49.5688 39.6517C43.9009 37.0144 45.1455 38.0878 44.0142 37.2189C46.8943 33.8148 51.2351 30.278 52.9324 18.8188C53.0662 17.9091 52.9529 17.3367 52.9324 16.6006C52.9221 16.1509 53.0249 15.9771 53.5393 15.9259C54.9587 15.7625 56.3372 15.3739 57.6023 14.6788C61.2747 12.6753 62.7559 9.38367 63.1055 5.43799C63.157 4.83484 63.0952 4.2113 62.4575 3.89441ZM30.4568 39.4065C24.9639 35.0927 22.2998 33.6718 21.199 33.7332C20.1704 33.7944 20.3557 34.97 20.5818 35.7367C20.8186 36.493 21.1272 37.0144 21.5591 37.6788C21.8574 38.1184 22.0632 38.7727 21.2607 39.2633C19.4915 40.3571 16.416 38.8953 16.272 38.8237C12.6924 36.718 9.69897 33.9375 7.59033 30.1349C5.55347 26.4753 4.37061 22.5499 4.17529 18.3589C4.12378 17.3468 4.42212 16.989 5.43018 16.8051C6.75708 16.5597 8.12524 16.5087 9.45215 16.7029C15.0581 17.5206 19.8311 20.025 23.8323 23.9913C26.116 26.2504 27.844 28.9491 29.6235 31.5864C31.5164 34.3873 33.553 37.0553 36.145 39.2429C37.0605 40.0095 37.791 40.5922 38.4905 41.0215C36.3816 41.2567 32.8638 41.3077 30.4568 39.4065ZM33.0901 22.4886C33.0901 22.0388 33.4502 21.681 33.9026 21.681C34.0056 21.681 34.0981 21.7015 34.1804 21.7322C34.2935 21.7731 34.3965 21.8344 34.4788 21.9264C34.6228 22.0695 34.7051 22.2739 34.7051 22.4886C34.7051 22.9384 34.345 23.2961 33.8923 23.2961C33.4397 23.2961 33.0901 22.9384 33.0901 22.4886ZM41.2676 26.6798C40.7432 26.8944 40.2185 27.0784 39.7144 27.0989C38.9326 27.1398 38.0789 26.8229 37.616 26.4344C36.896 25.8313 36.3816 25.494 36.1658 24.441C36.073 23.9913 36.1245 23.2961 36.2068 22.8975C36.3921 22.0388 36.1863 21.4868 35.5793 20.986C35.0857 20.577 34.4583 20.4646 33.769 20.4646C33.5117 20.4646 33.2751 20.3522 33.1003 20.2601C32.8123 20.1171 32.5757 19.7593 32.802 19.3197C32.874 19.1766 33.2239 18.8291 33.3062 18.7677C34.2422 18.2362 35.3223 18.4099 36.3201 18.8086C37.2458 19.1869 37.9453 19.882 38.9534 20.8633C39.9819 22.0491 40.167 22.3762 40.7534 23.2655C41.2163 23.9607 41.6379 24.6761 41.926 25.494C42.1008 26.0051 41.8745 26.4242 41.2676 26.6798Z"/></svg><span class="org">thevibeworks/</span><span class="name">deepseek-cli</span>
    </a>
    <!-- Nav and toggle travel together – they are the controls end of the
         masthead – but the toggle is beside the nav rather than inside it.
         Two reasons, and the second is the load-bearing one: a theme
         preference is not a section of the site, and on a phone the nav
         becomes a scrolling strip with a mask on it, which would take the
         toggle with it. A control nobody can see is worse than a control
         in the wrong list. -->
    <div class="bar-end">
      <nav class="sitenav" aria-label="Sections">
{nav_links(slug, root)}
        <a href="{REPO}">github&nbsp;&#8599;</a>
        <a href="{REPO}/releases">{RELEASE}</a>
      </nav>
      <button class="themetoggle" id="theme-toggle" type="button" hidden
              aria-label="Theme: auto. Click to change.">theme:&nbsp;<span class="val">auto</span></button>
    </div>
  </div>
</header>
{sea_band}<main id="main">
  <div class="wrap">
"""


def nav_links(current, root):
    out = []
    for slug, label in NAV:
        href = f"{root}{slug}" if slug else (root or "./")
        cur = ' aria-current="page"' if slug == current else ""
        out.append(f'      <a href="{href}"{cur}>{label}</a>')
    return "\n".join(out)


def crumb(title, root):
    if not title:
        return ""
    return (
        f'<nav class="crumb" aria-label="Breadcrumb">'
        f'<a href="{root or "./"}">deepseek-cli</a>'
        f'<span class="sep">/</span>{html.escape(title)}</nav>\n'
    )


def pager(slug, root):
    """Previous/next links. Sequential reading beats a wall of nav."""
    idx = [s for s, _ in NAV].index(slug)
    parts = ['<nav class="pager" aria-label="Pagination">']
    if idx > 0:
        s, label = NAV[idx - 1]
        href = f"{root}{s}" if s else (root or "./")
        parts.append(f'<a href="{href}"><span class="lbl">&larr; previous</span>{label}</a>')
    else:
        parts.append("<span></span>")
    if idx < len(NAV) - 1:
        s, label = NAV[idx + 1]
        parts.append(
            f'<a href="{root}{s}" style="text-align:right"><span class="lbl">next &rarr;</span>{label}</a>'
        )
    parts.append("</nav>")
    return "\n".join(parts)


FOOT = """  </div>
</main>
<footer class="foot">
  <div class="wrap">
    <span>
      <a href="{repo}">source</a> &middot;
      <a href="{repo}/blob/main/LICENSE">MIT</a> &middot;
      <a href="{site}/llms.txt">llms.txt</a> &middot;
      <a href="https://thevibeworks.github.io/">thevibeworks</a>
    </span>
    <span>unofficial &ndash; not affiliated with DeepSeek</span>
  </div>
</footer>
<script>
{toggle}
</script>
<script src="{root}waves.js" defer></script>
{extra}</body>
</html>
"""


def render(page):
    slug = page["slug"]
    depth = slug.count("/") if slug else 0
    root = "../" * depth if depth else ""
    body = head(
        slug=slug,
        title=page["title"],
        description=page["description"],
        keywords=page["keywords"],
        jsonld=page["jsonld"],
        crumb_title=page.get("crumb", ""),
        band_sea=page.get("band_sea", False),
    )
    body += crumb(page.get("crumb", ""), root)
    body += page["body"].replace("{{root}}", root or "./").replace("{{repo}}", REPO).replace("{{docs}}", DOCS)
    body += pager(slug, root)
    body += FOOT.format(
        repo=REPO, site=SITE, toggle=THEME_TOGGLE, root=root or "./",
        # Pages that ship an app rather than prose load it here, after the
        # theme script, so the markup it wires up already exists.
        extra=page.get("scripts", "").replace("{{root}}", root or "./"),
    )
    return body


SOFTWARE_JSONLD = """{
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  "name": "deepseek-cli",
  "alternateName": ["deepseek", "ds", "dscli"],
  "applicationCategory": "DeveloperApplication",
  "operatingSystem": "macOS, Linux, Windows",
  "description": "Command-line client for the whole DeepSeek API: chat completions in OpenAI, Anthropic Messages and OpenAI Responses formats, FIM completion, models and balance, with per-call cost and context-cache accounting.",
  "url": "https://thevibeworks.github.io/deepseek-cli/",
  "downloadUrl": "https://github.com/thevibeworks/deepseek-cli/releases",
  "codeRepository": "https://github.com/thevibeworks/deepseek-cli",
  "programmingLanguage": "Go",
  "license": "https://opensource.org/licenses/MIT",
  "isAccessibleForFree": true,
  "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
  "author": {"@type": "Organization", "name": "thevibeworks", "url": "https://github.com/thevibeworks"}
}"""


def tech_article(name, description, slug):
    return f"""{{
  "@context": "https://schema.org",
  "@type": "TechArticle",
  "headline": "{name}",
  "description": "{description}",
  "url": "{SITE}/{slug}",
  "isPartOf": {{"@type": "WebSite", "name": "deepseek-cli", "url": "{SITE}/"}},
  "author": {{"@type": "Organization", "name": "thevibeworks"}},
  "inLanguage": "en"
}}"""


def faq(pairs):
    items = ",".join(
        '{"@type":"Question","name":%s,"acceptedAnswer":{"@type":"Answer","text":%s}}'
        % (jstr(q), jstr(a))
        for q, a in pairs
    )
    return '{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[%s]}' % items


def jstr(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------

PAGES = []

PAGES.append(dict(
    slug="",
    title="deepseek-cli: the whole DeepSeek API from the terminal",
    description="A single Go binary for every DeepSeek API: chat completions in OpenAI, Anthropic and Responses formats, FIM, models and balance, with multi-turn that survives the reasoning round-trip and per-call cost accounting.",
    keywords="deepseek cli, deepseek api, deepseek command line, deepseek-flash, deepseek-v4-pro, deepseek-v4-flash, deepseek anthropic api, deepseek responses api, deepseek context cache, deepseek pricing, llm cli",
    jsonld=SOFTWARE_JSONLD,
    body="""
<section class="hero">
<h1><span class="caret">&gt;</span> deepseek-cli</h1>
<p class="lede">DeepSeek serves the same two models through four different wire
formats. Every other client picks one. This speaks all four &ndash; from one
binary, with the multi-turn bookkeeping kept straight and a running tally of
what each call cost.</p>

<p class="badges">
<img src="https://img.shields.io/github/v/release/thevibeworks/deepseek-cli?color=00c2e9&labelColor=0d0d0d&label=release" alt="Latest release" width="104" height="20" loading="lazy">
<img src="https://img.shields.io/badge/API%20coverage-6%2F6%20endpoints-00ff41?labelColor=0d0d0d" alt="API coverage: 6 of 6 endpoints" width="188" height="20" loading="lazy">
<img src="https://img.shields.io/badge/tests-302%20%C2%B7%2070%25%20covered-00ff41?labelColor=0d0d0d" alt="302 tests, 70 percent covered" width="166" height="20" loading="lazy">
<img src="https://img.shields.io/badge/DeepSeek%20API%20docs-2026--08--05-bf00ff?labelColor=0d0d0d" alt="Built against the DeepSeek API docs of 2026-08-05" width="196" height="20" loading="lazy">
<img src="https://img.shields.io/badge/models-flash%20%7C%20v4--pro-00c2e9?labelColor=0d0d0d" alt="Models: deepseek-flash and deepseek-v4-pro" width="134" height="20" loading="lazy">
</p>

<div class="cta">
<a class="btn" href="{{root}}install/">install</a>
<a class="btn alt" href="{{root}}playground/">try it, no key</a>
<a class="btn alt" href="{{root}}commands/">commands</a>
<a class="btn alt" href="{{repo}}">source</a>
</div>
</section>

<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">~/work</span></div>
<pre><code><span class="p">$</span> ds chat <span class="w">"explain this diff"</span> <span class="k">--file</span> changes.patch
<span class="o">The patch swaps the retry loop for exponential backoff, and stops
retrying 4xx responses &ndash; those would fail identically on a second try.</span>
<span class="c">&middot; flash &middot; 3.2k in (87% cached) &middot; 412 out (180 think) &middot; ~$0.000178 &middot; 2.1s</span></code></pre>
</div>

<h2 id="no-key">You do not need an API key to start</h2>
<p class="lede">Most tools open with "get an API key". This one opens with an
answer.</p>

<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">~/work</span></div>
<pre><code><span class="p">$</span> deepseek free
<span class="o">The free tier relays your prompts to DeepSeek through a gateway run by
this project. No account, no API key.</span>

<span class="c">  gateway   https://freeseek.1lm.io
  model     deepseek-flash
  per day   30 requests &middot; 60k input &middot; 20k output tokens
  privacy   prompts are relayed, not stored; only token counts are recorded</span>

<span class="o">Minting an anonymous token (20 bits of proof-of-work)&hellip;</span>
<span class="c">  solved 20 bits in 0.4s (1.0M hashes)</span>

<span class="o">Enrolled.</span>

<span class="p">$</span> deepseek chat <span class="w">"why is the sky blue"</span>
<span class="o">Sunlight is scattered by the atmosphere, and shorter wavelengths scatter
far more &ndash; Rayleigh scattering.</span>
<span class="c">&middot; flash &middot; 93 in &middot; 46 out (7 think) &middot; ~$0.000026 &middot; 1.56s</span></code></pre>
</div>

<p>About a second of CPU stands in for the signup &ndash; a proof-of-work
puzzle, which is the whole enrolment. No email, no card, no dashboard. There is
a <a href="{{root}}playground/">browser playground</a> on the same free tier
that shows you the equivalent command for whatever you set up in it.</p>

<p>A real API key always takes precedence, so this is a fallback for not having
one rather than a way around having one. The gateway is
<a href="{{repo}}/tree/main/gateway">in the repository</a> and meant to be
self-hostable; its <a href="{{repo}}/blob/main/gateway/DESIGN.md">design
notes</a> include the part most services leave out &ndash; why per-user quota
is <em>not</em> what keeps it solvent, and what is.</p>

<h2 id="why">Why this exists</h2>
<p>Wrapping six HTTP endpoints is not interesting on its own. Two things are,
and they are the reason this is not a shell function around <code>curl</code>.</p>

<ul class="grid">
<li class="card">
<h3>Multi-turn that does not 400</h3>
<p>With tools in play, DeepSeek rejects any request that fails to replay every
assistant <code>reasoning_content</code>. Without tools it ignores the same
field &ndash; so sending it just burns input tokens. <strong>Sessions get both
halves right</strong>, and you never think about it.</p>
</li>
<li class="card">
<h3>Cost you can actually see</h3>
<p>A cached input token is <strong>50&times; cheaper</strong> than an uncached
one. That split is invisible unless something reads
<code>prompt_cache_hit_tokens</code> and does the arithmetic. This does, on
every call, and keeps a <a href="{{root}}cost/">local ledger</a>.</p>
</li>
<li class="card">
<h3>Four formats, one binary</h3>
<p>Send the same prompt through the OpenAI, Anthropic and Responses formats and
<a href="{{root}}formats/">see what differs</a>. Useful when you are pointing
Claude Code or Codex at DeepSeek and something behaves oddly.</p>
</li>
<li class="card">
<h3>It carries the manual</h3>
<p>Every page of DeepSeek's API docs lives <em>inside</em> the binary, plus
the FAQ that is otherwise locked in a JavaScript bundle.
<code>ds docs ask</code> answers from them and
<strong>cites the page</strong> &ndash; so the answer is checkable against a
URL, not whatever a model remembers about an API that changes monthly.</p>
</li>
<li class="card">
<h3>Built for scripts and agents</h3>
<p>stdout is data, stderr is status, <code>--json</code> is the API's own
response body unwrapped. Exit codes separate <em>bad key</em> from <em>no
balance</em> from <em>rate limited</em>. <a href="{{root}}agents/">The
contract</a>.</p>
</li>
</ul>

<h2 id="quickstart">Quick start</h2>
<pre><code>curl -sL {{repo}}/raw/main/install.sh | sh

export DEEPSEEK_API_KEY=sk-...
ds check                      # is everything reachable?
ds chat "why is the sky blue"</code></pre>

<p><code>check</code> calls all six endpoints once and reports which answered.
It is the first thing to run when something is wrong and you do not yet know
whether the problem is the key, the balance, the network, a proxy in between,
or one specific endpoint.</p>

<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">ds check</span></div>
<pre><code><span class="c">https://api.deepseek.com</span>

<span class="p">ok</span>    GET /models                  141ms  deepseek-flash, deepseek-v4-pro
<span class="p">ok</span>    GET /user/balance            126ms  18.48 CNY
<span class="p">ok</span>    POST /chat/completions       651ms  5 in / 1 out
<span class="p">ok</span>    POST /anthropic/v1/messages  590ms  5 in / 1 out
<span class="p">ok</span>    POST /responses              595ms  5 in / 9 out
<span class="p">ok</span>    POST /beta/completions       379ms  4 in / 1 out

<span class="c">all endpoints reachable</span></code></pre>
</div>

<h2 id="selfhost">The API, explaining itself</h2>
<p>The tool that talks to an API should be able to answer questions about
it. This one carries DeepSeek's own documentation &ndash; 67 pages,
about 85KB compressed &ndash; and asks DeepSeek to answer from it.</p>

<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">ds docs ask</span></div>
<pre><code><span class="p">$</span> ds docs ask <span class="w">"when must I send reasoning_content back?"</span>
<span class="o">Send reasoning_content back only when the model performed a tool call
during that turn. In that case it must be passed back in all subsequent
turns, or the API returns a 400 error (guides/thinking_mode).</span>
<span class="c">answered from guides/thinking_mode, api/create-chat-completion &middot; docs built in, fetched today</span>
<span class="c">&middot; flash &middot; 5.3k in (39% cached) &middot; 116 out &middot; ~$0.000778 &middot; 2.2s</span></code></pre>
</div>

<p>Pages are selected locally and sent whole, with an instruction to answer
only from them. The same pages lead every request, so the second question
about an area <strong>hits the context cache</strong> &ndash; which is the
cost feature on this site demonstrating itself. Search, read and the
change log cost nothing and need no network:</p>

<pre><code>ds docs search "context cache"
ds docs show guides/kv_cache
ds docs changelog              # what DeepSeek shipped, newest first
ds docs sync                   # refresh the snapshot</code></pre>

<h2 id="commands">The commands</h2>
<p>One per endpoint, named for what it does rather than for its path.
Full reference on the <a href="{{root}}commands/">commands page</a>.</p>

<div class="tablewrap">
<table>
<thead><tr><th>Command</th><th>Endpoint</th><th>What it is for</th></tr></thead>
<tbody>
<tr><td><code>chat</code></td><td><code>POST /chat/completions</code></td><td>The default. OpenAI format, the one most tools speak.</td></tr>
<tr><td><code>anthropic</code></td><td><code>POST /anthropic/v1/messages</code></td><td>What Claude Code and the Anthropic SDKs speak.</td></tr>
<tr><td><code>respond</code></td><td><code>POST /responses</code></td><td>What Codex speaks. JSON Schema output lives only here.</td></tr>
<tr><td><code>fim</code></td><td><code>POST /beta/completions</code></td><td>Fill in the middle &ndash; the shape editors use for inline completion.</td></tr>
<tr><td><code>models</code></td><td><code>GET /models</code></td><td>Available models, joined with the published rate card.</td></tr>
<tr><td><code>balance</code></td><td><code>GET /user/balance</code></td><td>What is left, per currency.</td></tr>
<tr><td><code>tokens</code></td><td><code>POST /beta/completions</code></td><td>Exact token counts, from the model's own tokenizer.</td></tr>
<tr><td><code>docs</code></td><td><em>local</em></td><td>DeepSeek's own documentation, in the binary. Search, read, ask.</td></tr>
<tr><td><code>usage</code></td><td><em>local</em></td><td>What this CLI has spent, from its own ledger.</td></tr>
<tr><td><code>pricing</code></td><td><em>local</em></td><td>The rate card, the schedule, and the billing period right now.</td></tr>
<tr><td><code>session</code></td><td><em>local</em></td><td>The conversations <code>chat --continue</code> replays.</td></tr>
<tr><td><code>status</code></td><td><code>GET /models</code>, <code>/user/balance</code></td><td>Is it up, for this key, from here. Costs nothing.</td></tr>
<tr><td><code>check</code></td><td><em>all six</em></td><td>Preflight.</td></tr>
<tr><td><code>raw</code></td><td><em>anything</em></td><td>Escape hatch &ndash; any path, with auth and retries.</td></tr>
</tbody>
</table>
</div>

<h2 id="honest">What it does not do</h2>
<p>Worth knowing before you install it:</p>
<ul>
<li><strong>It does not run tool calls.</strong> It prints the calls a model
wants to make, which is what you need to develop a tool schema. Executing
model-chosen commands is an agent runtime and a much larger set of safety
questions.</li>
<li><strong>It is not a coding agent.</strong> No file editing, no repo
awareness, no loop. It sends a request and shows you the response.</li>
<li><strong>Costs are estimates.</strong> Computed from DeepSeek's published
USD rate card, not from your invoice. Token counts are exact, and they are what
gets stored, so old calls can be repriced when the card changes.</li>
<li><strong>Text only.</strong> The CLI sends text. Since 2026-09-10
<code>deepseek-flash</code> also takes images through chat completions and
Responses, and <code>deepseek-v4-pro</code> does not; the CLI has no flag
that sends one.</li>
</ul>
""",
))

PAGES.append(dict(
    slug="install/",
    crumb="install",
    title="Install deepseek-cli: binaries, Go, and the ds alias",
    description="Install the deepseek CLI on macOS, Linux or Windows: one-line installer, release binaries, or go install. Covers the ds and dscli aliases, API key configuration, and shell completion.",
    keywords="install deepseek cli, deepseek cli download, deepseek cli macos, deepseek cli linux, go install deepseek, deepseek api key setup, ds alias",
    jsonld=tech_article("Install deepseek-cli", "How to install the deepseek CLI and configure an API key.", "install/"),
    body="""
<h1>Install</h1>
<p class="lede">A single static binary with no runtime dependencies. Pick
whichever of these you trust most.</p>

<h2 id="script">One line</h2>
<p>Detects your platform, downloads the matching release, installs the binary
and both aliases:</p>
<pre><code>curl -sL {{repo}}/raw/main/install.sh | sh</code></pre>
<p class="small">Installs to <code>/usr/local/bin</code>; set
<code>PREFIX=$HOME/.local</code> to install without <code>sudo</code>. If you
would rather read it first &ndash; and you should, for anything piped to a
shell &ndash; it is <a href="{{repo}}/blob/main/install.sh">forty lines</a>.</p>

<h2 id="binaries">Release binaries</h2>
<p>From <a href="{{repo}}/releases">Releases</a>, for macOS, Linux and Windows
on both amd64 and arm64:</p>
<pre><code># macOS (Apple Silicon)
curl -sL {{repo}}/releases/latest/download/deepseek_darwin_arm64.tar.gz | tar xz
sudo mv deepseek /usr/local/bin/

# Linux (x86_64)
curl -sL {{repo}}/releases/latest/download/deepseek_linux_amd64.tar.gz | tar xz
sudo mv deepseek /usr/local/bin/</code></pre>
<p class="small">Every release ships a <code>checksums.txt</code>.</p>

<h2 id="go">Go</h2>
<pre><code>go install github.com/thevibeworks/deepseek-cli/cmd/deepseek@latest</code></pre>
<p>Requires Go 1.25 or later. The binary lands in <code>$(go env GOPATH)/bin</code>.</p>

<h2 id="aliases">ds and dscli</h2>
<p><code>deepseek</code> is eight characters to type many times a day. The
binary answers to <code>ds</code> and <code>dscli</code> as well.</p>
<p>These are <strong>symlinks to the same binary</strong>, not shell aliases,
so they work in scripts, <code>cron</code>, <code>Makefile</code>s and anywhere
else a shell alias would not exist. The binary notices which name invoked it,
so <code>ds --help</code> says <code>ds</code>.</p>
<pre><code>ds chat "why is the sky blue"
ds usage --since 7d</code></pre>
<p>The installer and <code>make install</code> create them. By hand:</p>
<pre><code>sudo ln -sf deepseek /usr/local/bin/ds
sudo ln -sf deepseek /usr/local/bin/dscli</code></pre>

<h2 id="key">The API key</h2>
<p>Get one from <a href="https://platform.deepseek.com/api_keys">platform.deepseek.com</a>,
then either put it in the environment:</p>
<pre><code>export DEEPSEEK_API_KEY=sk-...</code></pre>
<p>or, to keep it out of the environment entirely, in a file:</p>
<pre><code>mkdir -p ~/.config/deepseek &amp;&amp; chmod 700 ~/.config/deepseek
printf 'sk-...' &gt; ~/.config/deepseek/api_key
chmod 600 ~/.config/deepseek/api_key</code></pre>
<p>Precedence is <code>--api-key</code>, then <code>$DEEPSEEK_API_KEY</code>,
then the file.</p>

<h2 id="config">Configuration</h2>
<div class="tablewrap">
<table>
<thead><tr><th>Variable</th><th>Purpose</th><th>Default</th></tr></thead>
<tbody>
<tr><td><code>DEEPSEEK_API_KEY</code></td><td>API key</td><td>&ndash;</td></tr>
<tr><td><code>DEEPSEEK_BASE_URL</code></td><td>Override the base URL for proxies and gateways</td><td><code>https://api.deepseek.com</code></td></tr>
<tr><td><code>DEEPSEEK_CONFIG_DIR</code></td><td>Where the key file lives</td><td><code>~/.config/deepseek</code></td></tr>
<tr><td><code>DEEPSEEK_STATE_DIR</code></td><td>Usage ledger and saved conversations</td><td><code>~/.local/state/deepseek</code></td></tr>
</tbody>
</table>
</div>
<p>Both directories respect <code>XDG_CONFIG_HOME</code> and
<code>XDG_STATE_HOME</code>.</p>

<div class="note warn">
<span class="tag">careful</span>
<p>Setting <code>--base-url</code> sends your API key and your prompts to that
host instead of DeepSeek. Only point it at a gateway you control.</p>
</div>

<h2 id="verify">Verify</h2>
<pre><code>ds check</code></pre>
<p>Calls all six endpoints once with a one-token cap &ndash; the whole check
costs a fraction of a cent. Exit code 2 means the key is missing or rejected,
3 means the balance is exhausted.</p>

<h2 id="completion">Shell completion</h2>
<pre><code>ds completion zsh  &gt; "${fpath[1]}/_deepseek"    # zsh
ds completion bash &gt; /etc/bash_completion.d/deepseek
ds completion fish &gt; ~/.config/fish/completions/deepseek.fish</code></pre>
""",
))

PAGES.append(dict(
    slug="commands/",
    crumb="commands",
    title="deepseek-cli command reference: chat, anthropic, respond, fim, usage",
    description="Full reference for every deepseek CLI command and flag: chat completions, Anthropic Messages, OpenAI Responses, FIM, models, balance, pricing, usage ledger, sessions, check and raw, plus exit codes.",
    keywords="deepseek cli commands, deepseek chat completions cli, deepseek fim completion, deepseek cli flags, deepseek cli reference, deepseek json output, deepseek cli exit codes",
    jsonld=tech_article("deepseek-cli command reference", "Every command and flag in the deepseek CLI.", "commands/"),
    body="""
<h1>Commands</h1>
<p class="lede">Thirteen commands: seven wrap an endpoint, three read
local state, two are health checks, one is an escape hatch.
<code>--help</code> on any of them carries the same detail.</p>

<h2 id="chat">chat</h2>
<p><code>POST /chat/completions</code> &ndash; the default door, and the only
format that supports chat prefix completion.</p>
<pre><code>ds chat "why is the sky blue"
git diff | ds chat "write a commit message"
ds chat "explain" --file server.go --file server_test.go
ds chat "review this" --effort max
ds chat "and now in one line" --continue</code></pre>
<p>Arguments are the instruction; piped stdin and <code>--file</code> are the
material. All three compose.</p>

<div class="tablewrap">
<table>
<thead><tr><th>Flag</th><th>Effect</th></tr></thead>
<tbody>
<tr><td><code>-m, --model</code></td><td><code>deepseek-flash</code> (default) or <code>deepseek-v4-pro</code></td></tr>
<tr><td><code>-s, --system</code></td><td>System prompt, inline or <code>@file</code></td></tr>
<tr><td><code>--think on|off</code></td><td>Thinking mode. Default is the API's own, which is on</td></tr>
<tr><td><code>-e, --effort</code></td><td><code>low</code>, <code>high</code> or <code>max</code></td></tr>
<tr><td><code>--max-tokens</code></td><td>Cap generated tokens</td></tr>
<tr><td><code>--temperature</code>, <code>--top-p</code></td><td>Sampling. Both ignored in thinking mode</td></tr>
<tr><td><code>--stop</code></td><td>Stop sequence, repeatable, max 16</td></tr>
<tr><td><code>--response-format</code></td><td><code>text</code> or <code>json_object</code></td></tr>
<tr><td><code>--tool</code></td><td>Tool definition as JSON or <code>@file</code>, repeatable</td></tr>
<tr><td><code>--tool-choice</code></td><td><code>none</code>, <code>auto</code>, <code>required</code>, or a JSON object</td></tr>
<tr><td><code>--prefix</code></td><td>Beta: force the answer to start with this text</td></tr>
<tr><td><code>-f, --file</code></td><td>Attach a file's contents, repeatable</td></tr>
<tr><td><code>-c, --continue</code></td><td>Continue the conversation named <code>last</code></td></tr>
<tr><td><code>--session NAME</code></td><td>Read and write a named conversation</td></tr>
<tr><td><code>--stream=false</code></td><td>Wait for the whole answer</td></tr>
<tr><td><code>--reasoning=false</code></td><td>Hide the chain of thought</td></tr>
<tr><td><code>--logprobs</code>, <code>--top-logprobs</code></td><td>Token log probabilities</td></tr>
<tr><td><code>--user-id</code></td><td>Cache and scheduling isolation</td></tr>
</tbody>
</table>
</div>

<h3 id="multiturn">Multi-turn</h3>
<p>The API stores nothing, in any format, so conversations live on your
machine.</p>
<pre><code>ds chat "read this spec" --file spec.md --session review
ds chat "now list the risks"          --session review
ds session ls
ds session show review
ds session rm review</code></pre>
<p><code>--continue</code> is the session named <code>last</code>.</p>

<h3 id="interactive">Interactive</h3>
<p><code>-i</code> keeps the conversation open and prompts for the next
turn, instead of retyping <code>--continue</code>:</p>
<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">ds chat -i</span></div>
<pre><code><span class="p">$</span> ds chat <span class="k">-i</span> <span class="w">"walk me through this codebase"</span> <span class="k">--file</span> main.go
<span class="o">The entry point wires three things together...</span>
<span class="c">&middot; flash &middot; 2.1k in &middot; 180 out &middot; ~$0.000302 &middot; 1.8s</span>
<span class="p">&rsaquo;</span> now what would you change first
<span class="o">The retry loop, because...</span>
<span class="p">&rsaquo;</span> <span class="k">/model pro</span>
<span class="c">model deepseek-v4-pro</span>
<span class="p">&rsaquo;</span> <span class="c">^D</span>
<span class="c">bye &ndash; 4 messages saved as "last"; resume with: deepseek chat -c</span></code></pre>
</div>
<p>It is the same session machinery, so nothing is lost on exit &ndash;
<code>ds chat -c</code> resumes it and <code>ds session show last</code>
reads it. <code>/help</code> lists the slash commands: <code>/model</code>,
<code>/think</code>, <code>/effort</code>, <code>/system</code>,
<code>/file</code>, <code>/tokens</code>, <code>/docs</code>,
<code>/new</code>, <code>/save</code>.</p>
<p><code>^C</code> during an answer abandons that answer and keeps the
conversation; <code>^D</code> leaves. It needs a terminal and refuses to
combine with <code>--json</code> &ndash; for scripted multi-turn use
<code>--session</code>, which is what it is built on.</p>

<h3 id="tools">Tools</h3>
<pre><code>ds chat "weather in Hangzhou?" --tool @weather.json
# tool_call call_00_hUj... get_weather({"city": "Hangzhou"})</code></pre>
<p>One tool file works against every format &ndash; both the OpenAI
<code>parameters</code> and the Anthropic <code>input_schema</code> spellings
are accepted. The calls are printed, never executed.</p>

<h2 id="anthropic">anthropic</h2>
<p><code>POST /anthropic/v1/messages</code> &ndash; the format Claude Code, the
Anthropic SDKs and the Claude desktop app speak.</p>
<pre><code>ds anthropic "hello"
ds anthropic "hello" --model claude-opus-4-1 --json</code></pre>
<p>Claude model names are accepted and remapped server-side. The usage line
shows both names so the cost stays traceable to the model that actually ran.
See <a href="{{root}}formats/">formats</a> for the mapping.</p>

<h2 id="respond">respond</h2>
<p><code>POST /responses</code> &ndash; the format Codex speaks. JSON Schema
structured output lives only here.</p>
<pre><code>ds respond "Berlin" -s "Return city and country." --schema @city.json</code></pre>
<p>There is no server-side web search any more. DeepSeek removed the
<code>web_search</code> tool from the Responses API on 2026-09-10, with V4.1
Flash; the <a href="https://api-docs.deepseek.com/guides/responses_api">Responses
API guide</a> now lists it among the built-in tools that are ignored. The
<code>--web-search</code> flag fails with that reason and sends nothing,
rather than bill a request that answers from memory as if it had searched.
To ground an answer, search on your side and pass the results with
<code>--file</code> or stdin.</p>
<p>Both models, since V4-Pro's official release &ndash; it was flash-only
before 2026-08-12.</p>

<h2 id="fim">fim</h2>
<p><code>POST /beta/completions</code> &ndash; give it a prefix and an optional
suffix; it writes the middle.</p>
<pre><code>ds fim "def add(a, b):" --suffix "    return result"
ds fim --prefix @head.go --suffix @tail.go --max-tokens 200</code></pre>
<p>Beta, with two hard limits: output caps at 4K tokens, and it never thinks.</p>

<h2 id="tokens">tokens</h2>
<p>Exact token counts, from the tokenizer that will bill you.</p>
<pre><code>ds tokens "why is the sky blue"
ds tokens --file main.go --file main_test.go
git diff | ds tokens
ds tokens --offline --file huge.log     # free local estimate</code></pre>
<p>DeepSeek ships no count-tokens endpoint and no Go tokenizer &ndash; only a
Python demo and two rules of thumb. But the FIM endpoint takes a raw prompt
with no chat template around it and reports <code>prompt_tokens</code> for
exactly the bytes sent, plus one BOS token. Subtract the one and the count
is exact.</p>
<p>That measurement is <strong>a real request</strong>: the text goes to
DeepSeek and is billed as input, the same as sending it would have been.
The cost prints on stderr every time. <code>--offline</code> uses
DeepSeek's published character ratios instead &ndash; free, and an upper
bound that says so.</p>

<h2 id="docs">docs</h2>
<p>DeepSeek's own API documentation, compiled into the binary.</p>
<pre><code>ds docs                          # every page
ds docs search "context cache"
ds docs show guides/thinking_mode
ds docs ask "does FIM support thinking?"
ds docs changelog                # releases, newest first
ds docs sync                     # refresh from the mirror</code></pre>
<p>67 pages, about 85KB compressed: every page of
<a href="{{docs}}">api-docs.deepseek.com</a> plus the FAQ, which lives
outside that site as a JSON blob inside a JavaScript bundle and is not
otherwise readable as text.</p>
<p>Only <code>ask</code> costs anything. It selects pages locally, sends
them whole, and instructs the model to answer from them and cite the page,
so a claim can be checked against a URL. Every command here prints how old
the snapshot is, and every page keeps the upstream URL it came from.</p>

<h2 id="status">status</h2>
<pre><code>ds status</code></pre>
<p>Is the API reachable right now, with this key, from this machine. Two
calls that generate no tokens, so it is free and safe to run in a loop.
That is a different question from
<a href="https://status.deepseek.com/">DeepSeek's incident page</a>, which
reports outages affecting everyone &ndash; a working API behind a broken
proxy looks fine there and broken here.</p>

<h2 id="models">models</h2>
<pre><code>ds models</code></pre>
<p>The API's model list joined with the published rate card, so the price is on
screen next to the model you are about to pick. <code>--json</code> returns the
API's list alone.</p>

<h2 id="balance">balance</h2>
<pre><code>ds balance</code></pre>
<p>Lists every currency the account holds &ndash; a real account returns both a
USD and a CNY row. Exits 3 when exhausted, the same code a 402 produces
anywhere else, so a script can check once up front.</p>

<h2 id="pricing">pricing</h2>
<pre><code>ds pricing</code></pre>
<p>The rate card, the time-of-day schedule, and the billing period in effect
right now &ndash; local, UTC and Beijing time, plus when the period next
changes. Computed locally from the same schedule the cost estimates use, so
nothing is spent asking. See the <a href="{{root}}pricing/">pricing
page</a> for the same table in the browser.</p>

<h2 id="usage">usage</h2>
<pre><code>ds usage                  # today
ds usage --since 7d
ds usage --entries --json # individual calls</code></pre>
<p>Reports the local ledger. See <a href="{{root}}cost/">cost</a>.</p>

<h2 id="check">check</h2>
<pre><code>ds check</code></pre>
<p>Calls all six endpoints once. Every probe runs even after one fails,
because "all six rejected the key" is a different diagnosis from "only
<code>/responses</code> is unhappy".</p>

<h2 id="raw">raw</h2>
<pre><code>ds raw /models
ds raw /chat/completions --data @request.json
ds raw /anthropic/v1/messages --data @req.json --anthropic-auth</code></pre>
<p>Any path, with this CLI's auth, base URL, retries and error reporting.
Every other command is a typed convenience over this one, so an endpoint
DeepSeek ships tomorrow is reachable today.</p>

<h2 id="global">Global flags</h2>
<div class="tablewrap">
<table>
<thead><tr><th>Flag</th><th>Effect</th></tr></thead>
<tbody>
<tr><td><code>--json</code></td><td>Print the API's own response body, unwrapped</td></tr>
<tr><td><code>--jq EXPR</code></td><td>Filter that body through <code>jq</code></td></tr>
<tr><td><code>--api-key</code>, <code>--base-url</code></td><td>Override the resolved values</td></tr>
<tr><td><code>--timeout</code></td><td>Default 10m, matching how long the API may hold a connection before inference starts</td></tr>
<tr><td><code>-v</code>, <code>-vv</code></td><td>Log HTTP to stderr; <code>-vv</code> adds bodies</td></tr>
<tr><td><code>--no-stats</code></td><td>Suppress the token/cost line</td></tr>
<tr><td><code>--no-ledger</code></td><td>Do not record the call</td></tr>
</tbody>
</table>
</div>

<h2 id="exit">Exit codes</h2>
<div class="tablewrap">
<table>
<thead><tr><th class="num">Code</th><th>Meaning</th><th>What to do</th></tr></thead>
<tbody>
<tr><td class="num">0</td><td>success</td><td>&ndash;</td></tr>
<tr><td class="num">1</td><td>error</td><td>Read stderr</td></tr>
<tr><td class="num">2</td><td>auth</td><td>Key missing or rejected. Do not retry</td></tr>
<tr><td class="num">3</td><td>no balance</td><td>Top up. Do not retry</td></tr>
<tr><td class="num">4</td><td>rate limited</td><td>Back off, then retry</td></tr>
<tr><td class="num">130</td><td>interrupted</td><td>&ndash;</td></tr>
</tbody>
</table>
</div>
<p>Transport failures and 429/5xx are already retried internally with backoff,
so a non-zero exit means your own retry loop probably will not help either.</p>
""",
))

PAGES.append(dict(
    slug="formats/",
    crumb="formats",
    title="The four DeepSeek API formats, compared: deepseek-cli",
    description="DeepSeek exposes the same two models through four API formats. What differs between /chat/completions, /anthropic/v1/messages, /responses and FIM: auth, thinking controls, tools, and the token-accounting convention that trips up cost tracking.",
    keywords="deepseek anthropic api, deepseek openai compatible, deepseek responses api, deepseek claude code, deepseek codex, deepseek api format comparison, deepseek cache_read_input_tokens, deepseek model mapping",
    jsonld=faq([
        ("Which DeepSeek API format should I use?",
         "Use the OpenAI /chat/completions format unless you have a reason not to: it is the most widely supported and the only one with chat prefix completion. Use /anthropic/v1/messages when the surrounding tooling speaks Anthropic Messages, such as Claude Code. Use /responses when you need JSON Schema structured output, or when the tool is Codex. It no longer offers server-side web search: DeepSeek removed that tool on 2026-09-10. Use FIM only for fill-in-the-middle code completion."),
        ("Does DeepSeek's Anthropic endpoint count tokens the same way?",
         "No. On /anthropic/v1/messages the usage.input_tokens field excludes cache reads, so the full prompt is input_tokens plus cache_read_input_tokens. The OpenAI chat and Responses formats use the opposite convention, where the input count already includes cached tokens. Treating them the same misprices every cached call."),
        ("What happens if I send a Claude model name to DeepSeek?",
         "It is remapped server-side. Model names starting with claude-opus map to deepseek-v4-pro; claude-sonnet and claude-haiku map to deepseek-flash; anything unrecognised also falls back to deepseek-flash."),
        ("Can DeepSeek accept images?",
         "deepseek-flash does, since the V4.1 Flash release of 2026-09-10: JPEG, PNG, GIF and WebP, through the chat completions and Responses formats. deepseek-v4-pro does not. The deepseek CLI sends text only."),
    ]),
    body="""
<h1>Four wire formats</h1>
<p class="lede">DeepSeek exposes the same two models &ndash;
<code>deepseek-flash</code> and <code>deepseek-v4-pro</code> &ndash; through
four different request shapes, so that existing ecosystems can point at it
without code changes. They are not interchangeable.</p>

<h2 id="which">Which one to use</h2>
<div class="tablewrap">
<table>
<thead><tr><th>Format</th><th>Path</th><th>Reach for it when</th></tr></thead>
<tbody>
<tr><td><strong>OpenAI chat</strong><br><code>ds chat</code></td><td><code>/chat/completions</code></td><td>Default. Widest tool support, and the only format with chat prefix completion.</td></tr>
<tr><td><strong>Anthropic Messages</strong><br><code>ds anthropic</code></td><td><code>/anthropic/v1/messages</code></td><td>The surrounding tooling speaks Anthropic &ndash; Claude Code, the Anthropic SDKs, the Claude desktop app.</td></tr>
<tr><td><strong>OpenAI Responses</strong><br><code>ds respond</code></td><td><code>/responses</code></td><td>You need JSON Schema output. Also what Codex speaks. (Its server-side web search was removed upstream on 2026-09-10.)</td></tr>
<tr><td><strong>FIM</strong><br><code>ds fim</code></td><td><code>/beta/completions</code></td><td>Fill-in-the-middle code completion. No chat structure at all.</td></tr>
</tbody>
</table>
</div>

<h2 id="differences">What actually differs</h2>
<div class="tablewrap">
<table>
<thead><tr><th></th><th>chat</th><th>anthropic</th><th>respond</th><th>fim</th></tr></thead>
<tbody>
<tr><th>Auth header</th><td>Bearer</td><td><code>x-api-key</code></td><td>Bearer</td><td>Bearer</td></tr>
<tr><th><code>max_tokens</code></th><td>optional</td><td><strong>required</strong></td><td>optional</td><td>optional</td></tr>
<tr><th>Thinking toggle</th><td><code>thinking.type</code></td><td><code>thinking.type</code></td><td><code>reasoning.effort: none</code></td><td>never thinks</td></tr>
<tr><th>Effort control</th><td><code>reasoning_effort</code></td><td><code>output_config.effort</code></td><td><code>reasoning.effort</code></td><td>&ndash;</td></tr>
<tr><th>JSON Schema output</th><td>&ndash;</td><td>&ndash;</td><td><strong>yes</strong></td><td>&ndash;</td></tr>
<tr><th>Server-side web search</th><td>&ndash;</td><td>&ndash;</td><td>removed 2026-09-10</td><td>&ndash;</td></tr>
<tr><th>Prefix completion</th><td><strong>yes</strong> (beta path)</td><td>&ndash;</td><td>&ndash;</td><td>&ndash;</td></tr>
<tr><th>Models</th><td>both</td><td>both</td><td>both</td><td>both</td></tr>
<tr><th>Stream terminator</th><td><code>data: [DONE]</code></td><td><code>message_stop</code></td><td><code>response.completed</code></td><td><code>data: [DONE]</code></td></tr>
</tbody>
</table>
</div>

<h2 id="tokens">The token-accounting trap</h2>
<p>This is the one that silently corrupts cost tracking, and it is not stated
in the published docs. The formats disagree about what
<code>input_tokens</code> means.</p>

<div class="note">
<span class="tag">verified against the live API</span>
<p>The same prompt, sent both ways. <code>/chat/completions</code> reported
<code>prompt_tokens: 289</code>. <code>/anthropic/v1/messages</code> reported
<code>input_tokens: 33</code> with
<code>cache_read_input_tokens: 256</code>.</p>
<p><strong>33 + 256 = 289.</strong> On the Anthropic endpoint,
<code>input_tokens</code> <em>excludes</em> cache reads. On the OpenAI chat and
Responses endpoints, the input count <em>includes</em> them.</p>
</div>

<div class="tablewrap">
<table>
<thead><tr><th>Format</th><th>Full prompt is</th><th>Cached portion</th></tr></thead>
<tbody>
<tr><td>chat</td><td><code>prompt_tokens</code></td><td><code>prompt_cache_hit_tokens</code></td></tr>
<tr><td>anthropic</td><td><code>input_tokens</code> <strong>+</strong> <code>cache_read_input_tokens</code></td><td><code>cache_read_input_tokens</code></td></tr>
<tr><td>respond</td><td><code>input_tokens</code></td><td><code>input_tokens_details.cached_tokens</code></td></tr>
</tbody>
</table>
</div>

<p>Get it backwards and a heavily-cached Anthropic call looks 8&times; cheaper
than it was. <code>deepseek-cli</code> normalises all three into one shape
before pricing anything, and
<a href="{{repo}}/blob/main/internal/deepseek/usage_test.go">pins the
difference in tests</a> using those exact numbers.</p>

<h2 id="mapping">Claude model names</h2>
<p>The Anthropic endpoint accepts Claude model names and remaps them
server-side, which is what lets tools with hard-coded model lists work:</p>
<div class="tablewrap">
<table>
<thead><tr><th>You send</th><th>You get</th></tr></thead>
<tbody>
<tr><td><code>claude-opus-*</code></td><td><code>deepseek-v4-pro</code></td></tr>
<tr><td><code>claude-sonnet-*</code>, <code>claude-haiku-*</code></td><td><code>deepseek-flash</code></td></tr>
<tr><td>anything unrecognised</td><td><code>deepseek-flash</code></td></tr>
</tbody>
</table>
</div>
<p>Because billing follows the model that actually ran, the usage line prints
both names:</p>
<pre><code>$ ds anthropic "hello" --model claude-opus-4-1
&middot; claude-opus-4-1&rarr;pro &middot; 10 in &middot; 8 out &middot; ~$0.000011 &middot; 0.9s</code></pre>

<h2 id="reasoning">The reasoning round-trip</h2>
<p>In thinking mode the chain of thought comes back alongside the answer. What
you do with it on the next turn is not optional:</p>
<ul>
<li>If the request carried <code>tools</code>, every assistant message's
<code>reasoning_content</code> <strong>must</strong> be sent back on every
later request. Omit it and the API answers <code>400</code>.</li>
<li>If it did not, the field is ignored server-side &ndash; so replaying it
spends input tokens on text the model discards.</li>
</ul>
<p>Sessions in this CLI keep the reasoning stored either way, and decide per
request whether to put it on the wire.</p>

<h2 id="limits">Shared limits</h2>
<ul>
<li><strong>Images on flash only.</strong> Since 2026-09-10
<code>deepseek-flash</code> takes images through chat completions and
Responses; <code>deepseek-v4-pro</code> is text only.</li>
<li><strong>Thinking is on by default</strong>, and what its template costs
depends on <code>--effort</code>: on V4 flash it was +79 input tokens at the
default, +92 at <code>max</code>, and <strong>nothing at all</strong> at
<code>low</code> &ndash; where the model still reasons. V4.1 Flash has not
been re-measured.
<a href="{{root}}cost/#thinking">The measured table</a>.</li>
<li><strong>Slow starts are normal.</strong> The API holds the connection with
<code>: keep-alive</code> comments for up to ten minutes before inference
begins under load.</li>
<li><strong>One error envelope</strong> across all four:
<code>{"error":{"message","type","param","code"}}</code>.</li>
</ul>
""",
))

PAGES.append(dict(
    slug="cost/",
    crumb="cost",
    title="What DeepSeek actually costs: cache math and a local usage ledger",
    description="DeepSeek's context cache makes a cached input token 50x cheaper than an uncached one on flash and 30x on pro. How the deepseek CLI prices every call, what the local usage ledger records, and the caveats on every figure it prints.",
    keywords="deepseek pricing, deepseek api cost, deepseek context cache, deepseek cache hit tokens, deepseek token cost calculator, deepseek flash price, deepseek v4.1 flash price, deepseek usage tracking",
    jsonld=tech_article("What DeepSeek actually costs", "Pricing, context-cache savings, and the deepseek CLI usage ledger.", "cost/"),
    body="""
<h1>Cost</h1>
<p class="lede">DeepSeek's headline feature is a disk-backed context cache that
makes a repeated prompt prefix thirty to fifty times cheaper. Since
2026-08-16 a second lever sits on top of it: the hour of the day, worth 2&times;.
Neither is visible unless something is counting &ndash; so this counts.</p>

<h2 id="card">The rate card</h2>
<p>USD per 1M tokens. Peak hours are 01:00&ndash;04:00 and 06:00&ndash;10:00
UTC, Monday to Friday; every other hour, the whole weekend and every Chinese
public holiday are off-peak at half the peak rate. The
<a href="{{root}}pricing/">pricing page</a> carries the full schedule and
names the period you are in right now:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Model</th><th>Period</th><th class="num">Input (cached)</th><th class="num">Input (miss)</th><th class="num">Output</th></tr></thead>
<tbody>
<tr><td rowspan="2"><code>deepseek-flash</code></td><td>off-peak</td><td class="num">$0.003</td><td class="num">$0.15</td><td class="num">$0.60</td></tr>
<tr><td>peak</td><td class="num">$0.006</td><td class="num">$0.30</td><td class="num">$1.20</td></tr>
<tr><td rowspan="2"><code>deepseek-v4-pro</code></td><td>off-peak</td><td class="num">$0.022</td><td class="num">$0.66</td><td class="num">$1.98</td></tr>
<tr><td>peak</td><td class="num">$0.044</td><td class="num">$1.32</td><td class="num">$3.96</td></tr>
</tbody>
</table>
</div>
<p>The retired names <code>deepseek-v4-flash</code> and
<code>deepseek-v4-flash-vision-exp</code> still work: V4.1 Flash serves them,
at the <code>deepseek-flash</code> price. <code>ds models</code> prints the card in force next to the live model
list, so the price is on screen when you pick, and <code>ds pricing</code>
prints the full schedule with the period you are in right now.</p>

<h2 id="cache">What the cache is worth</h2>
<p>On flash, a cache hit costs <strong>1/50th</strong> of a miss per token;
on pro, 1/30th. The same 2,900-token prompt, sent twice, on the V4 flash
card of the day, where the ratio was 1/31st:</p>
<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">measured 2026-08-17, off-peak</span></div>
<pre><code><span class="p">$</span> ds chat <span class="w">"..."</span> <span class="k">--system</span> @prefix.txt
<span class="o">one</span>
<span class="c">&middot; flash &middot; 2.9k in &middot; 1 out &middot; ~$0.000642 &middot; 580ms</span>

<span class="p">$</span> ds chat <span class="w">"..."</span> <span class="k">--system</span> @prefix.txt
<span class="o">two</span>
<span class="c">&middot; flash &middot; 2.9k in (97% cached) &middot; 1 out &middot; ~$0.000043 &middot; 630ms</span></code></pre>
</div>
<p>A 15&times; drop on the whole call, for changing nothing but sending the
same prefix again. It is 15&times; and not 31&times; because the 3% that
changed &ndash; the tail of the prompt, and the question itself &ndash;
still bills at the miss rate: the realised saving is always the rate ratio
times how much of the prompt you kept identical. On today's flash card the
same call drops about 20&times;. Hence the practical rule:
<strong>put the stable part of a prompt first</strong> &ndash; same system
prompt, same files, in the same order &ndash; and let the variable part come
last.</p>
<div class="note">
<span class="tag">a trap worth knowing</span>
<p><code>ds tokens</code> counts by sending the text to the FIM endpoint, so
it warms the cache: measure the cache with two <code>chat</code> calls, or
the first one is already a hit.</p>
</div>

<h2 id="thinking">The thinking surcharge</h2>
<p>Thinking mode is on by default and adds a fixed template to your input
before generating a single reasoning token. The size of that template is
<strong>constant regardless of prompt length</strong> &ndash; but it is not
the same at every effort level, and at the low levels it is not there at
all while the model still reasons.</p>

<div class="note">
<span class="tag">measured against the live API, 2026-08-05</span>
<p>Two prompts, 10 and 36 tokens, every level run twice. The surcharge is
exactly constant: 89&minus;10 = 115&minus;36 = 79.</p>
</div>

<div class="tablewrap">
<table>
<thead><tr><th><code>--effort</code></th><th class="num">V4 flash</th><th class="num">pro</th><th>thinking</th></tr></thead>
<tbody>
<tr><td><code>none</code></td><td class="num">+0</td><td class="num">+0</td><td>off entirely</td></tr>
<tr><td><code>minimal</code>, <code>low</code></td><td class="num"><strong>+0</strong></td><td class="num"><strong>+0</strong></td><td>on</td></tr>
<tr><td><code>medium</code>, <code>high</code>, <code>xhigh</code></td><td class="num">+79</td><td class="num">+0</td><td>on</td></tr>
<tr><td><code>max</code></td><td class="num">+92</td><td class="num">+79</td><td>on</td></tr>
</tbody>
</table>
</div>
<p>The flash column is V4 Flash, which was retired on 2026-09-10.
<code>deepseek-flash</code>, and the retired names that now route to it,
have not been re-measured: a single probe on 2026-09-18 read +26 at
<code>high</code>, not +79. Treat the column as history until the table
is re-run.</p>

<p>Two of those levels are in no DeepSeek documentation at all.
<code>none</code> is documented only for the Responses API, but the chat
endpoint takes it and it disables thinking exactly as
<code>--think off</code> does. <code>minimal</code> is undocumented
everywhere. The API rejects only genuinely unknown values, with
<code>unknown variant</code>, which is how this list was established.</p>

<p>The practical consequence: on flash, <code>--effort low</code> removes
the entire input surcharge and <em>keeps</em> the chain of thought. On a
short factual lookup at the default effort, that template is most of the
bill.</p>

<pre><code>ds tokens "your prompt here"           # what it costs at default effort
ds tokens "your prompt here" -e low    # what it costs without the template</code></pre>

<h2 id="ledger">The ledger</h2>
<p>Every call prints one line to stderr and appends one row to
<code>~/.local/state/deepseek/usage.jsonl</code>:</p>
<pre><code>{"ts":"2026-09-18T05:18:12Z","api":"chat","model":"deepseek-flash",
 "in":3242,"cache_hit":3200,"cache_miss":42,"out":1,
 "cost_usd":0.0000165,"saved_usd":0.00047,"ms":1041}</code></pre>
<p>Token counts are exact and are what gets stored; the cost field is a
convenience. That is deliberate &ndash; when DeepSeek changes the rate card,
every historical row can be repriced.</p>

<pre><code>ds usage                  # today
ds usage --since 7d
ds usage --since all --json
ds usage --entries        # individual calls</code></pre>

<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">ds usage --since 7d</span></div>
<pre><code>                 CALLS  IN     CACHED  OUT    COST
deepseek-flash   184    2.1M   78%     94k    $0.13
deepseek-v4-pro  12     88k    41%     11k    $0.06
total            196    2.2M   77%     105k   $0.19

<span class="c">by format: chat 170, anthropic 14, responses 8, fim 4</span>
<span class="c">context cache saved ~$0.26 (1.7M of 2.2M prompt tokens replayed)</span>
<span class="c">costs are estimates from the published USD rate card, not billed amounts</span></code></pre>
</div>

<p>The savings line is the one worth watching. It is what the cached tokens
<em>would</em> have cost at the miss rate, minus what they did cost &ndash;
which is the number that tells you whether prompt structuring is paying off.</p>

<h2 id="caveats">What these numbers are not</h2>
<div class="note warn">
<span class="tag">read this before quoting a figure</span>
<ul>
<li><strong>Estimates, not invoices.</strong> Computed from the published USD
rate card. Your account may bill in another currency &ndash;
<code>ds balance</code> shows which.</li>
<li><strong>The hour is part of the price.</strong> Since 2026-08-16
16:00 UTC a call costs twice as much inside a peak window as outside it,
so an estimate that ignores the clock is wrong for seven hours a day.
Every call is priced at the card in force at the moment it was made, and
the <a href="#ledger">ledger</a> keeps token counts rather than
dollars, so history reprices correctly under whichever card was real.</li>
<li><strong>The cache discount has moved twice.</strong> On the old
flat card a cached input token cost 1/50th of a miss on flash and 1/120th
on pro; the V4 card of 2026-08-16 settled both at about 1/30th; V4.1
Flash (2026-09-10) put flash back at 1/50th, and pro stayed at 1/30th.
Still the biggest lever on a bill.</li>
<li><strong>Local only.</strong> The ledger records calls made by this CLI on
this machine. It knows nothing about your other clients.</li>
</ul>
</div>
<p><code>--no-ledger</code> skips the write, <code>--no-stats</code> hides the
line, and neither ever fails the command that produced it &ndash; you asked for
a completion, not for bookkeeping.</p>
""",
))

PAGES.append(dict(
    slug="pricing/",
    crumb="pricing",
    title="DeepSeek API pricing: the schedule, the peak hours, and the period right now",
    description="DeepSeek has billed peak/off-peak since 16:00 UTC on 2026-08-16: peak hours 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday, at twice the off-peak rate, with weekends and Chinese public holidays off-peak all day. Since the V4.1 Flash release of 2026-09-10, deepseek-flash costs $0.003 / $0.15 / $0.60 per 1M off-peak. The full schedule, the numbers per model in both periods, the cards they replaced, and a strip that reads your clock and names the billing period you are in right now.",
    keywords="deepseek pricing, deepseek api pricing, deepseek price increase 2026, deepseek repricing, deepseek peak hours, deepseek off-peak pricing, deepseek peak off-peak billing, deepseek api cost, deepseek v4 flash price, deepseek v4 pro price, deepseek pricing 2026-08-16, deepseek new rate card, deepseek token price, deepseek weekend off-peak, deepseek peak weekdays only, deepseek holiday pricing, deepseek chinese public holidays off-peak, deepseek v4 flash vision exp price, deepseek flash price, deepseek v4.1 flash price, deepseek price cut 2026-09-10",
    jsonld=faq([
        ("What does the DeepSeek API cost right now?",
         "It depends on the hour and the day. Per 1M tokens (cache hit / cache miss / output): deepseek-flash is $0.003 / $0.15 / $0.60 off-peak and $0.006 / $0.30 / $1.20 peak; deepseek-v4-pro is $0.022 / $0.66 / $1.98 off-peak and $0.044 / $1.32 / $3.96 peak. Peak hours are 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday; every other hour, the whole weekend and every Chinese public holiday are off-peak at half the peak rate. The retired names deepseek-v4-flash and deepseek-v4-flash-vision-exp are served by V4.1 Flash and bill at the deepseek-flash rates."),
        ("What are DeepSeek's peak hours?",
         "01:00-04:00 and 06:00-10:00 UTC, Monday to Friday. The boundaries are defined in UTC; in Beijing time (UTC+8) they read 09:00-12:00 and 14:00-18:00. Every other hour is off-peak, at half the peak rate. Since 16:00 UTC on 2026-08-22 weekends bill off-peak all day, on the Beijing calendar, so the weekend starts at 16:00 UTC on Friday and peak is 35 hours a week rather than 49. Chinese public holidays are off-peak all day too."),
        ("Is the DeepSeek API cheaper on Chinese public holidays?",
         "Yes. A weekday that is a public holiday in China bills off-peak for all 24 hours of the Beijing date, which starts at 16:00 UTC the day before. DeepSeek added this to the pricing page footnote in September 2026. In 2027 that covers 18 weekdays, from New Year's Day to National Day; the longest stretch is Spring Festival, off-peak from 10:00 UTC on 4 February to 01:00 UTC on 15 February."),
        ("When did DeepSeek's peak/off-peak pricing start?",
         "At 16:00 UTC on August 16, 2026, which is midnight in Beijing. Before that instant every hour billed at the flat card published 2026-08-02; from it, DeepSeek bills peak/off-peak on a new, higher card."),
        ("How much did DeepSeek raise its API prices?",
         "Against the flat card it replaced, deepseek-v4-pro peak is 3x on cache-miss input ($0.435 to $1.32 per 1M), 4.6x on output ($0.87 to $3.96) and 12x on cache-hit input ($0.003625 to $0.044). Off-peak is half of each of those, so the smallest increase at any hour is still 1.5x on cache-miss input. The rise is steepest where the old card was cheapest."),
        ("Did DeepSeek cut prices with V4.1 Flash?",
         "Yes, on Flash only. From the V4.1 Flash release of 2026-09-10, deepseek-flash costs $0.003 / $0.15 / $0.60 per 1M tokens off-peak (cache hit / cache miss / output), down from $0.007 / $0.22 / $0.66 for deepseek-v4-flash: 57% less on cached input, 32% on uncached input, 9% on output. Peak is still double. deepseek-v4-pro did not change. DeepSeek published the date but no time; the deepseek CLI switches cards at 11:00 UTC that day, an inferred instant."),
        ("Is DeepSeek's off-peak price the same as the old price?",
         "No. Off-peak is half of peak, but on a higher base than the flat card of 2026-08-02. Even after the V4.1 Flash cut, a flash cache-miss input token costs $0.15 per 1M off-peak against the flat card's $0.14, and output $0.60 against $0.28: the cheapest hour still costs more than any hour did before the switch."),
        ("How do I check the current DeepSeek billing period from the terminal?",
         "Run `deepseek pricing`. It prints the period in effect (flat, off-peak or peak) with your local, UTC and Beijing time, when the period next changes, and both rate cards, all computed locally from the same schedule the CLI's cost estimates use. `deepseek pricing --json` emits the same as JSON."),
    ]),
    body="""
<h1>Pricing</h1>
<p class="lede">Since 16:00 UTC on 2026-08-16, what a DeepSeek token costs
depends on the hour you spend it in &ndash; and, since 2026-08-22, on the
day of the week too. Since 2026-09-10 Flash costs less at every hour. This
page carries the schedule, every card, and a strip that reads your clock &ndash; the same data the
CLI's estimates switch on, so the page and <code>ds pricing</code> can
never disagree.</p>

<h2 id="now">Right now</h2>
<div class="note" id="price-now">
<span class="tag">your clock decides</span>
<p id="price-now-line">""" + price_now_verdict() + """</p>
</div>

<h2 id="schedule">The schedule</h2>
<p>One table drives everything on this page: each row is a billing period,
its window in UTC minutes, the days it applies on, the multiplier on that
era's base card, and the instant the row takes effect. The strip above, the CLI's
estimates and <code>ds pricing</code> all read the same rows.</p>
<div class="tablewrap">
<table>
<thead><tr><th>Period</th><th>Window</th><th>Days</th><th class="num">Multiplier</th><th>Effective from</th></tr></thead>
<tbody>
""" + price_schedule_rows() + """
</tbody>
</table>
</div>
<p>The windows are defined in UTC, not Beijing &ndash; in Beijing time
(UTC+8) the peak hours read 09:00&ndash;12:00 and 14:00&ndash;18:00, which
is the Chinese working day. The off-peak window covers the whole European
and American working day, so batch work that can move west should.</p>
<p><strong>Weekends have billed off-peak all day since 2026-08-22 16:00
UTC</strong> (00:00 Beijing, Sunday 23 August). The weekend is the
<em>Beijing</em> Saturday and Sunday, so it turns over at 16:00 UTC, not
at midnight UTC &ndash; a Friday evening in Europe is already Saturday
upstream. That takes peak from 49 hours a week to 35, and it is the one
part of this schedule DeepSeek never put in its changelog: the
announcement sat in a footnote for a few days and the live page now
carries only the settled rule. It survives
<a href="https://web.archive.org/web/20260822141620/https://api-docs.deepseek.com/quick_start/pricing/">in
the Internet Archive</a>. If you are holding batch work for a cheap hour,
hold it for Saturday instead.</p>
<p id="holidays"><strong>Chinese public holidays bill off-peak all day
too.</strong> They follow the Beijing date, like weekends. DeepSeek names no
calendar; the strip and the CLI use the State Council's notice for
<a href="https://www.gov.cn/zhengce/content/202611/content_7085101.htm">2027</a>,
days off in lieu included:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Holiday</th><th>Off-peak all day, Beijing dates</th></tr></thead>
<tbody>
""" + holiday_rows("2027") + """
</tbody>
</table>
</div>

<h2 id="after">The card</h2>
<p>USD per 1M tokens, in force since the V4.1 Flash release of 2026-09-10.
Off-peak is half of peak by construction. Flash got cheaper on every item
&ndash; 57% on cached input, 32% on uncached input, 9% on output &ndash;
and pro did not change:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Model</th><th>Period</th><th class="num">Input (cached)</th><th class="num">Input (miss)</th><th class="num">Output</th></tr></thead>
<tbody>
<tr><td rowspan="2"><code>deepseek-flash</code></td><td>off-peak</td><td class="num">$0.003</td><td class="num">$0.15</td><td class="num">$0.60</td></tr>
<tr><td>peak</td><td class="num">$0.006</td><td class="num">$0.30</td><td class="num">$1.20</td></tr>
<tr><td rowspan="2"><code>deepseek-v4-pro</code></td><td>off-peak</td><td class="num">$0.022</td><td class="num">$0.66</td><td class="num">$1.98</td></tr>
<tr><td>peak</td><td class="num">$0.044</td><td class="num">$1.32</td><td class="num">$3.96</td></tr>
</tbody>
</table>
</div>
<p>The retired names <code>deepseek-v4-flash</code> and
<code>deepseek-v4-flash-vision-exp</code> still work: V4.1 Flash serves them,
at the <code>deepseek-flash</code> price.</p>
<p>The CLI switches cards at <strong>04:00 UTC on 2026-09-10</strong>, the
instant DeepSeek's <a href="https://api-docs.deepseek.com/news/news260910">release
note</a> gives: &ldquo;New pricing takes effect at 04:00 UTC on Sept 10,
2026.&rdquo; The pricing page itself carries no time, and until 2026-09-18 we
used an inferred 11:00 UTC, bracketed by our docs mirror fetching the old card
at 04:50 UTC and the new one at 11:27 UTC.</p>
<p>The <a href="{{root}}cost/#cache">context cache</a> stays the biggest
lever: a cached input token costs 1/50th of a miss on flash and 1/30th on
pro. Prompt structure still dominates a bill &ndash; it is worth up to
50&times;, where the hour of the day is worth 2&times;.</p>

<h2 id="before">What it replaced</h2>
<!-- claim:historical -->
<p>Two superseded cards. They are here because the
<a href="{{root}}cost/#ledger">ledger</a> keeps token counts rather than
dollars, so every call reprices under the card it was actually billed
at.</p>
<p>From 2026-08-16 16:00 UTC to the V4.1 cut, flash was
<code>deepseek-v4-flash</code> on a card more than twice as dear on cached input; pro's
rows were the same as today's:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Model</th><th>Period</th><th class="num">Input (cached)</th><th class="num">Input (miss)</th><th class="num">Output</th></tr></thead>
<tbody>
<tr><td rowspan="2"><code>deepseek-v4-flash</code></td><td>off-peak</td><td class="num">$0.007</td><td class="num">$0.22</td><td class="num">$0.66</td></tr>
<tr><td>peak</td><td class="num">$0.014</td><td class="num">$0.44</td><td class="num">$1.32</td></tr>
</tbody>
</table>
</div>
<p>Before that, the flat card published 2026-08-02 billed at every hour
until 2026-08-16 16:00 UTC:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Model</th><th class="num">Input (cached)</th><th class="num">Input (miss)</th><th class="num">Output</th></tr></thead>
<tbody>
<tr><td><code>deepseek-v4-flash</code></td><td class="num">$0.0028</td><td class="num">$0.14</td><td class="num">$0.28</td></tr>
<tr><td><code>deepseek-v4-pro</code></td><td class="num">$0.003625</td><td class="num">$0.435</td><td class="num">$0.87</td></tr>
</tbody>
</table>
</div>
<p>Peak output on pro is 4.6&times; that card; peak cached input is
12&times; it. The published increase was steepest exactly where the old
card was cheapest, and the V4.1 cut has not brought flash back under it
at any hour.</p>

<h2 id="cli">The same answer in the terminal</h2>
<pre><code>ds pricing            # period right now, local + UTC + Beijing, both cards
ds pricing --json     # the same, as JSON for scripts</code></pre>
<p>Computed locally from the same schedule &ndash; no network call, nothing
spent. The <a href="{{root}}cost/">cost estimates</a> price each call with
the card in force at the moment it was made, which is what lets one ledger
span every era. The <a href="{{root}}cost/#ledger">ledger</a> stores exact
token counts rather than dollar amounts, so historical calls can always be
repriced under whatever card was, or becomes, real.</p>

<h2 id="source">Source</h2>
<p>The numbers are DeepSeek's own, from the official
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a> page, which
dropped the flat card and now shows only these two periods. The CLI carries
the same page offline &ndash; <code>ds docs show quick_start/pricing</code>
&ndash; and <code>ds docs sync</code> refreshes it, so the terminal copy,
this page and the estimates trace to one upstream.</p>
<p>They are also checked against the bill. A 188,542-token cache-miss call
to pro, made off-peak on 2026-08-17, settled at <strong>0.84 CNY</strong>
&ndash; 4.46 CNY per 1M against the published off-peak 4.5, where the old
flat card would have made it 3.0. The page and the billing system agree.
The V4.1 Flash card has not been checked against a bill yet.</p>

<script id="price-schedule" type="application/json">""" + price_schedule_json() + """</script>
""",
    scripts='<script src="{{root}}pricing.js" defer></script>\n',
))

PAGES.append(dict(
    slug="bench/",
    crumb="bench",
    title="DeepSeek V4.1 Flash benchmarks, the V4 launch table, and the kill line",
    description="DeepSeek-V4.1-Flash (deepseek-flash) as DeepSeek's changelog scores it, next to V4-Pro-0813 on the benchmarks both charts name; the dated V4 launch table against Kimi K3, GLM-5.2, Claude Opus 4.8 and Fable 5; and the economics idea behind the DeepSeek kill line.",
    keywords="deepseek v4.1 flash benchmarks, deepseek-flash benchmarks, deepseek v4.1 flash vs v4 pro, deepseek v4 pro benchmarks, deepseek v4 pro vs claude, deepseek vs gpt-5.6, deepseek vs kimi k3, deepseek vs glm, deepseek 斩杀线, deepseek kill line, deepseek v4 pro 0813, deepseek agent benchmarks, terminal bench deepseek, deepswe, toolathlon",
    jsonld=faq([
        ("How does DeepSeek-V4.1-Flash score?",
         "On DeepSeek's changelog entry of 2026-09-10: Terminal-Bench 2.1 90.6, DeepSWE v1.1 74.2, GPQA Diamond 90.9, CyberGym 88.1, HLE 36.8 (39.1 on the text-only subset), HLE with tools 63.9, Agents' Last Exam 31.8, Codeforces rating 3471. Of the five benchmarks that DeepSeek's V4-Pro-0813 chart also names, Flash is ahead on four (Terminal-Bench 2.1, CyberGym, Agents' Last Exam, HLE with tools) and behind on HLE without tools. These are vendor numbers from two charts a month apart, not an independent head-to-head."),
        ("Should I use deepseek-flash or deepseek-v4-pro?",
         "deepseek-flash, unless your own measurements say otherwise. DeepSeek's 2026-09-10 release note says V4.1 Flash is ahead of V4-Pro on performance, cost, speed and total runtime, and its published scores back that on most shared benchmarks. It is also about 4x cheaper on uncached input and 3x on output, and it takes images, which pro does not. deepseek-v4-pro stays available at an unchanged price."),
        ("How does DeepSeek-V4-Pro score against other models on agent benchmarks?",
         "On DeepSeek's own launch-day chart (2026-08-12), V4-Pro-0813 scores Terminal-Bench 2.1 87.9, DeepSWE 62.7, Toolathlon-Verified 74.1, CyberGym 83.3, HLE-with-tools 60.0 and AutomationBench 31.8. It sits in the same cluster as Kimi K3, Claude Fable 5 and Opus 4.8: within a point of Fable 5 on Terminal-Bench (88.0) and CyberGym (83.1), ahead of Opus 4.8 on several execution suites, but behind Kimi K3 on Terminal-Bench, DeepSWE, Toolathlon and DSBench-Hard. These are vendor numbers from one harness and are not yet independently reproduced."),
        ("What did the V4-Pro GA (0813) checkpoint change over the preview?",
         "The model ID and the rate card did not change; the checkpoint did. Against the April V4-Pro preview, DeepSeek's chart shows large agentic gains: DeepSWE 12.8 to 62.7, DSBench-Hard 31.1 to 67.2, CyberGym 52.7 to 83.3, Terminal-Bench 2.1 72.1 to 87.9, Toolathlon 55.9 to 74.1. Jumps that size point to agent post-training and better tool-error handling rather than a new base model, and none of them are independently verified yet."),
        ("What is the DeepSeek kill line (斩杀线)?",
         "The kill line is a community idea that DeepSeek's price-to-capability ratio sets a threshold that removes the reason to exist for any model that is both weaker and more expensive. On the card in force since 2026-08-16, V4-Pro is 7.6x cheaper than GPT-5.6 Sol on cache-miss input off-peak (3.8x at peak), 15x cheaper on output (7.6x peak) and 23x cheaper on cache-hit input (11x peak). The repricing narrowed all three: on the flat card that ran until then the figures were 11.5x, 34.5x and 138x. It does not kill the frontier: the strongest closed models still finish the hardest tasks in fewer turns. It kills the middle, where a model costs more and does less."),
        ("Is DeepSeek-V4-Pro better than Claude or GPT for coding agents?",
         "Per attempt, the strongest closed models remain more reliable on the hardest multi-step tasks and usually need less steering. Per dollar, V4-Pro changes the arithmetic: its cheap cached input makes repeated review, parallel workers and long tool loops affordable in a way per-token-stronger models are not. The practical answer is to route by role, run an internal bake-off, and measure successful-task cost, not per-token price."),
    ]),
    body="""
<h1>Benchmarks</h1>
<p class="lede"><code>deepseek-flash</code>, DeepSeek-V4.1-Flash since
2026-09-10, is the default model here and the one this page recommends.
Below: how DeepSeek scores it, the V4 launch table from August kept as
dated history, and the economics argument the Chinese community calls the
<span lang="zh">斩杀线</span>, the kill line. Every number is DeepSeek's own
unless marked otherwise; read the caveats first.</p>

<h2 id="v41-flash">2026-09-10 &middot; V4.1 Flash, as DeepSeek scores it</h2>
<p>From the <a href="{{docs}}/updates">changelog</a> entry of 2026-09-10 and
the <a href="{{docs}}/news/news260910">release note</a>, which says V4.1
Flash is ahead of V4-Pro &ldquo;on performance, cost, speed &amp; total
runtime&rdquo;. Where DeepSeek's V4-Pro-0813 chart names the same benchmark,
its score sits alongside; nothing else is compared:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Benchmark</th><th class="num">V4.1 Flash (2026-09-10)</th><th class="num">V4-Pro 0813 (2026-08-12)</th></tr></thead>
<tbody>
<tr><td>Terminal-Bench 2.1</td><td class="num">90.6</td><td class="num">87.9</td></tr>
<tr><td>CyberGym</td><td class="num">88.1</td><td class="num">83.3</td></tr>
<tr><td>Agents' Last Exam</td><td class="num">31.8</td><td class="num">25.7</td></tr>
<tr><td>HLE, with tools</td><td class="num">63.9</td><td class="num">60.0</td></tr>
<tr><td>HLE, no tools</td><td class="num">36.8 (39.1 text-only)</td><td class="num">42.7</td></tr>
</tbody>
</table>
</div>
<p>The rest of the changelog's list has no V4-Pro counterpart under the
same name: DeepSWE v1.1 74.2, GPQA Diamond 90.9, Codeforces 3471, MathArena
Apex 65.6, NL2Repo-Bench 65.4, SEC-Bench Pro 62.8, Automation-Bench 54.8,
ProgramBench 20.3, Terminal-Bench 3.0 30.0 and 4.0 31.2. Two charts a month
apart can differ in harness and settings, so read the right-hand column as
context, not as a controlled head-to-head. On price there is nothing to
qualify: flash is about 4&times; cheaper than pro on uncached input and
3&times; on output, and it takes images, which pro does not.</p>


<h2 id="table">The V4 launch table (2026-08-12)</h2>
<!-- claim:historical -->
<p>History: the V4 generation as it launched, before V4.1 Flash retired
V4 Flash. Higher is better. HLE is shown as without-tools / with-tools. Every figure
is from DeepSeek's GA chart of 2026-08-12; a dash means the vendor did not
report it.</p>

<div class="note warn">
<span class="tag">read this before quoting a number</span>
<ul>
<li><strong>Vendor numbers, one harness.</strong> The table is DeepSeek's own
agent-benchmark chart, published 2026-08-12 with the GA. A score is a
model-and-harness result, not a model-only one, and no independent same-harness
run of 0813 exists yet. Treat these as the claim, not the verdict.</li>
<li><strong>No GPT-5.6 column.</strong> DeepSeek's chart compares against Kimi
K3, GLM-5.2, Claude Opus 4.8 and Fable 5 only. GPT figures elsewhere on this
page are drawn from those vendors' own releases and are cross-vendor, so they
are looser still.</li>
<li><strong>Kimi and GLM are single-sourced.</strong> Those two columns appear
only on the extended variant of the chart; the shared columns are identical
across every copy, so the numbers are consistent, but the Kimi and GLM rows
rest on one source.</li>
<li><strong>Independent history says be careful.</strong> The one held-out
check on the V4-Pro <em>preview</em>, from NIST/CAISI, put it closer to GPT-5
and roughly eight months behind the frontier, below its self-reported
position. No equivalent 0813 evaluation exists yet.</li>
</ul>
</div>
<div class="tablewrap">
<table>
<thead><tr>
<th>Benchmark</th>
<th class="num">V4-Pro 0813</th>
<th class="num">V4-Flash 0731</th>
<th class="num">Kimi K3</th>
<th class="num">GLM-5.2</th>
<th class="num">Opus 4.8</th>
<th class="num">Fable 5</th>
</tr></thead>
<tbody>
<tr><td>Terminal-Bench 2.1</td><td class="num">87.9</td><td class="num">82.7</td><td class="num">88.3</td><td class="num">81.6</td><td class="num">85.0</td><td class="num">88.0</td></tr>
<tr><td>DeepSWE</td><td class="num">62.7</td><td class="num">54.4</td><td class="num">67.5</td><td class="num">46.2</td><td class="num">58.0</td><td class="num">70.0</td></tr>
<tr><td>Toolathlon-Verified</td><td class="num">74.1</td><td class="num">70.3</td><td class="num">76.5</td><td class="num">59.9</td><td class="num">76.2</td><td class="num">77.9</td></tr>
<tr><td>CyberGym</td><td class="num">83.3</td><td class="num">76.7</td><td class="num">80.0</td><td class="num">&ndash;</td><td class="num">78.3</td><td class="num">83.1</td></tr>
<tr><td>NL2Repo</td><td class="num">61.5</td><td class="num">54.2</td><td class="num">&ndash;</td><td class="num">48.9</td><td class="num">69.7</td><td class="num">&ndash;</td></tr>
<tr><td>AutomationBench</td><td class="num">31.8</td><td class="num">25.1</td><td class="num">30.8</td><td class="num">12.9</td><td class="num">27.2</td><td class="num">29.1</td></tr>
<tr><td>DSBench-FullStack</td><td class="num">71.1</td><td class="num">68.7</td><td class="num">63.0</td><td class="num">51.8</td><td class="num">71.6</td><td class="num">77.2</td></tr>
<tr><td>DSBench-Hard</td><td class="num">67.2</td><td class="num">59.6</td><td class="num">73.7</td><td class="num">54.5</td><td class="num">71.7</td><td class="num">68.3</td></tr>
<tr><td>Agents' Last Exam</td><td class="num">25.7</td><td class="num">25.2</td><td class="num">24.5</td><td class="num">23.9</td><td class="num">25.7</td><td class="num">&ndash;</td></tr>
<tr><td>HLE (no / tools)</td><td class="num">42.7/60.0</td><td class="num">37.8/51.5</td><td class="num">43.5/56.0</td><td class="num">40.5/54.7</td><td class="num">49.8/57.9</td><td class="num">53.3/63.0</td></tr>
</tbody>
</table>
</div>
<p>The honest read of the row-by-row: V4-Pro is <strong>within a point of Fable
5</strong> on Terminal-Bench and CyberGym, <strong>ahead of Opus 4.8</strong> on
Terminal-Bench, DeepSWE, CyberGym and AutomationBench, and <strong>behind Kimi
K3</strong> on Terminal-Bench, DeepSWE, Toolathlon and DSBench-Hard. It is in
the cluster, not clear of it. On knowledge without tools (HLE) the closed
models still lead. V4 Flash trailed V4 Pro across the board at a fifth of the
price; its successor, V4.1 Flash, is <a href="#v41-flash">scored above
V4-Pro-0813</a> on most of the benchmarks both charts name.</p>

<h2 id="delta">What V4-Pro's GA changed (2026-08-13)</h2>
<!-- claim:historical -->
<p>The model ID stayed <code>deepseek-v4-pro</code> and the
<a href="{{root}}cost/">rate card</a> did not move. What moved is the
checkpoint. Against the April preview, DeepSeek's own chart shows the gains
landing almost entirely in the agentic and SWE suites:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Benchmark</th><th class="num">Preview</th><th class="num">GA 0813</th><th class="num">Delta</th></tr></thead>
<tbody>
<tr><td>DeepSWE</td><td class="num">12.8</td><td class="num">62.7</td><td class="num">+49.9</td></tr>
<tr><td>DSBench-Hard</td><td class="num">31.1</td><td class="num">67.2</td><td class="num">+36.1</td></tr>
<tr><td>CyberGym</td><td class="num">52.7</td><td class="num">83.3</td><td class="num">+30.6</td></tr>
<tr><td>DSBench-FullStack</td><td class="num">41.8</td><td class="num">71.1</td><td class="num">+29.3</td></tr>
<tr><td>NL2Repo</td><td class="num">38.5</td><td class="num">61.5</td><td class="num">+23.0</td></tr>
<tr><td>Toolathlon-Verified</td><td class="num">55.9</td><td class="num">74.1</td><td class="num">+18.2</td></tr>
<tr><td>Terminal-Bench 2.1</td><td class="num">72.1</td><td class="num">87.9</td><td class="num">+15.8</td></tr>
</tbody>
</table>
</div>
<p>A near five-fold jump on DeepSWE is not a new base model. Gains shaped like
this come from agent post-training: better tool-error recovery, better context
policy, reinforcement on the harness the benchmark runs in. That is real and it
is useful, and it is also exactly the kind of gain that can be harness-specific,
which is why the caveats above matter and why the preview numbers are the floor,
not these.</p>

<h2 id="kill-line">The kill line (<span lang="zh">斩杀线</span>)</h2>
<p>The term comes from Chinese gaming: the <span lang="zh">斩杀线</span> is the
health threshold below which a target can be executed outright. Applied to
models, the idea is that DeepSeek's price-to-capability ratio draws a line, and
any model that is <em>both weaker and more expensive</em> falls below it and has
no reason to be chosen. The lever is price, and the gap is not small:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Per 1M tokens</th><th class="num">flash</th><th class="num">v4-pro</th><th class="num">GPT-5.6 Sol</th><th class="num">flash is cheaper by</th><th class="num">pro is cheaper by</th></tr></thead>
<tbody>
<tr><td>input, cache miss</td><td class="num">$0.15 / $0.30</td><td class="num">$0.66 / $1.32</td><td class="num">$5.00</td><td class="num">33x / 17x</td><td class="num">7.6x / 3.8x</td></tr>
<tr><td>input, cache hit</td><td class="num">$0.003 / $0.006</td><td class="num">$0.022 / $0.044</td><td class="num">$0.50</td><td class="num">167x / 83x</td><td class="num">23x / 11x</td></tr>
<tr><td>output</td><td class="num">$0.60 / $1.20</td><td class="num">$1.98 / $3.96</td><td class="num">$30.00</td><td class="num">50x / 25x</td><td class="num">15x / 7.6x</td></tr>
</tbody>
</table>
</div>
<p class="small">DeepSeek cells read <strong>off-peak / peak</strong>: pro on the
card in force since 2026-08-16 16:00 UTC, flash (<code>deepseek-flash</code>,
V4.1) on the lower card of 2026-09-10. They are a conversion of the RMB
card (pro: &yen;4.5 / &yen;0.15 / &yen;13.5 per 1M off-peak, double at peak)
at one consistent rate. GPT-5.6 Sol prices are from OpenAI's own listing.
The <a href="{{root}}pricing/">pricing page</a> has the full schedule.</p>
<p>Since 2026-09-10 the line is drawn by flash, not pro: it is the cheaper
model and, on DeepSeek's own numbers, the <a href="#v41-flash">higher-scoring
one</a> on most shared benchmarks.</p>
<div class="note warn">
<span class="tag">the repricing moved this line</span>
<!-- claim:historical -->
<p>Pro's ratios were <strong>11.5x / 138x / 34.5x</strong> on the flat card
that ran until 2026-08-16. The cache-hit column is where the argument
lived &ndash; a 138x edge is what made replayed context, parallel reviewers
and long tool loops nearly free &ndash; and it is now 23x off-peak, 11x at
peak. That is still a large advantage. It is no longer a different
category, and any plan that was built on the old number should be
re-costed rather than assumed.</p>
</div>
<p>The sober version matters as much as the slogan. The kill line is real for
the <em>middle</em> of the market: a model that costs more than DeepSeek's
and scores below it is hard to justify, and that is most of the field. It is <strong>not</strong> real for the frontier. On the hardest
multi-step work the strongest closed models still finish in fewer turns and
need less steering, and per-attempt reliability is a thing you can measure in
wall-clock and interventions, not just in dollars. DeepSeek does not have to win
per attempt to win per dollar, and it does not have to win per dollar to lose
the one task where getting it right the first time is the whole job.</p>

<h2 id="practice">What it means in practice</h2>
<p>The economics only pay off if the workflow is built for them. Three moves,
each of which this CLI is shaped to support:</p>
<ul>
<li><strong>Start on flash.</strong> <code>deepseek-flash</code> is the
default everywhere in this CLI, and DeepSeek's 2026-09-10 note puts it ahead
of V4-Pro on performance, cost and speed. Keep
<code>deepseek-v4-pro</code> for a task where your own bake-off says it
lands more often; <code>ds chat -m deepseek-v4-pro</code> is the one flag,
and the <a href="{{root}}formats/">Anthropic remap</a> sends
<code>claude-opus-*</code> there.</li>
<li><strong>Structure prompts for the cache.</strong> A cached input token
costs 1/50th of an uncached one on flash, 1/30th on pro. Keep the system prompt, tool schemas,
repository map and durable instructions in an identical prefix and put the
volatile part last; <code>ds usage</code> reports what the cache saved so you
can see whether it is working. This is where the cache-hit column turns from
a table cell into a bill &ndash; and since the repricing hit that column
hardest, it is worth more attention now, not less.</li>
<li><strong>Schedule what can be scheduled.</strong> The same call costs
half as much outside 01:00&ndash;04:00 and 06:00&ndash;10:00 UTC, Monday to
Friday &ndash; and the whole weekend and every Chinese public holiday are
off-peak. Batch evaluation, bulk
review and overnight agent runs are exactly the workloads that can move;
<code>ds pricing</code> says which period you are in.</li>
<li><strong>Measure successful-task cost, not per-token price.</strong> A
cheaper model that retries five times can cost more than a dearer one that lands
first. The <a href="{{root}}cost/#ledger">ledger</a> stores exact token counts
per call, so you can price a whole task under any rate card, including the one
that has not been announced yet.</li>
</ul>

<h2 id="sources">Sources</h2>
<p>The V4.1 Flash scores are DeepSeek's changelog entry of 2026-09-10,
also carried offline by <code>ds docs changelog</code>. The launch table and
the preview deltas are transcribed from DeepSeek's official agent-benchmark
chart, published on the
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a> page and
circulated on 2026-08-12; the extended variant carrying the Kimi K3 and GLM-5.2
columns was the widest copy available. Rate-card figures are DeepSeek's own and
OpenAI's own. The independent-evaluation caveat refers to the NIST/CAISI review
of the V4-Pro preview. Numbers change fast and vendor charts are vendor charts;
cross-check a live leaderboard before betting on a single cell.</p>
""",
))

PAGES.append(dict(
    slug="news/",
    crumb="news",
    title="DeepSeek API news: deepseek-flash is the default, web search is gone, V4.1 Flash cuts the price",
    description="What is changing around the DeepSeek API: this project defaults to deepseek-flash everywhere and the Responses API's server-side web_search is gone; DeepSeek-V4.1-Flash shipped 2026-09-10 as deepseek-flash, on a lower Flash card, with the V4 Flash names retired; peak/off-peak billing went live at 2026-08-16 16:00 UTC and is confirmed against a real bill, DeepSeek ships dsh (DeepSeek Harness), its official open-source agent harness, V4-Pro's official release (DeepSeek-V4-Pro-0813), V4-Flash's official release, and what each one means for a call.",
    keywords="deepseek v4.1 flash, deepseek-flash, deepseek web_search removed, deepseek responses api web search, deepseek v4.1 flash price, deepseek price cut, deepseek-v4-flash retired, deepseek harness, dsh, @deepseek-ai/dsh, install dsh, dsh plugins, dsh skills, dsh-plugin, dsh vs claude code, deepseek cli vs dsh, deepseek v4 pro release, deepseek v4 pro ga, deepseek-v4-pro-0813, deepseek api price increase, deepseek price rise 2026, deepseek peak hour pricing, deepseek peak off-peak billing, deepseek repricing 2026-08-16, deepseek new prices live, deepseek api news, deepseek api changelog, deepseek v4 flash release, deepseek pricing change",
    jsonld=faq([
        ("Does DeepSeek's Responses API still have web search?",
         "No. DeepSeek removed the server-side web_search tool from the Responses API with the V4.1 Flash release of 2026-09-10; the Responses API guide now lists it among the built-in tools that are ignored. A request that still sends it is answered without searching: a probe on 2026-09-18 billed 21 input tokens, where one search request used to bill about 40,000. The deepseek CLI's respond --web-search now fails with that reason, and the free tier refuses the tool."),
        ("What is DeepSeek-V4.1-Flash?",
         "DeepSeek's Flash model since 2026-09-10, with native image input, called as deepseek-flash. It retired V4 Flash and V4 Flash Vision Exp; their names, deepseek-v4-flash and deepseek-v4-flash-vision-exp, are still accepted, are served by V4.1 Flash and bill at the Flash price. The Flash card fell to $0.003 / $0.15 / $0.60 per 1M tokens off-peak (cache hit / cache miss / output), from $0.007 / $0.22 / $0.66. deepseek-v4-pro continues with its card unchanged."),
        ("Is DeepSeek V4-Pro officially released?",
         "Yes. On 2026-08-12 the model version on DeepSeek's Models & Pricing page changed to DeepSeek-V4-Pro-0813, ending the preview that had run since 2026-04-24. The model ID is unchanged (deepseek-v4-pro), the rate card is unchanged, and the release focuses on agentic post-training rather than new pretraining."),
        ("What is dsh (DeepSeek Harness)?",
         "dsh is DeepSeek's official open-source agent harness, released 2026-08-13 as deepseek-ai/deepseek-harness on GitHub and @deepseek-ai/dsh on npm (MIT). It is in developer preview with compatibility-breaking changes promised. Everything in it is a plugin, built on the Cordis runtime; `npx @deepseek-ai/dsh web` starts its Web UI. The official repository does not accept external pull requests, and there is no plugin marketplace or registry: discovery is the dsh-plugin GitHub topic, with the ecosystem explicitly delegated to the community."),
        ("Is dsh the same as deepseek-cli?",
         "No. dsh (DeepSeek Harness) is DeepSeek's official agent harness: it runs an agent loop, executes tools, and manages plugins, skills and sessions. deepseek-cli is an unofficial single-binary API client: it sends one request in any of DeepSeek's four wire formats, prints the response and its estimated cost, and carries DeepSeek's API documentation offline. They are complementary, not competing: run agents with dsh, and use deepseek-cli to check a key, price a call, debug the wire formats, or query the docs."),
        ("Did DeepSeek raise its API prices?",
         "Yes. The increase took effect at 16:00 UTC on 2026-08-16 and is live: DeepSeek now bills peak/off-peak, with peak hours 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday, at twice the off-peak rate; every other hour, the whole weekend since 2026-08-22, and every Chinese public holiday since September 2026 are off-peak. The flat card is gone from the official pricing page. Against it, deepseek-v4-pro peak is 3x on cache-miss input, 4.6x on output and 12x on cache-hit input; off-peak is half of each. This resolved both the undated broad price rise announced on 2026-08-06 and the undated peak-hour policy announced in June 2026."),
        ("What are DeepSeek's current API prices?",
         "Per 1M tokens (cache hit / cache miss / output), deepseek-flash is $0.003 / $0.15 / $0.60 off-peak and $0.006 / $0.30 / $1.20 peak, on the card in force since the V4.1 Flash release of 2026-09-10; deepseek-v4-pro, unchanged since 16:00 UTC on 2026-08-16, is $0.022 / $0.66 / $1.98 off-peak and $0.044 / $1.32 / $3.96 peak. In RMB, flash is 0.02 / 1 / 4 yuan off-peak and 0.04 / 2 / 8 yuan peak, and pro is 0.15 / 4.5 / 13.5 yuan off-peak and 0.3 / 9 / 27 yuan peak. Peak hours are 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday; every other hour, the whole weekend and every Chinese public holiday are off-peak."),
        ("Which hours are cheapest on the DeepSeek API?",
         "Every hour outside 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday, which bill at half the peak rate, and since 2026-08-22 the whole weekend, on the Beijing calendar, so the cheap window opens at 16:00 UTC on Friday. Chinese public holidays are cheap all day as well. Those peak windows are 09:00-12:00 and 14:00-18:00 Beijing time, the Chinese working day, so the whole European and American working day is off-peak. Batch and agent work that can be scheduled should run off-peak; the saving is exactly 2x."),
        ("Where can I follow DeepSeek API changes?",
         "DeepSeek's own change log lives at api-docs.deepseek.com/updates. The deepseek CLI carries the same documentation inside the binary: `deepseek docs changelog` prints it offline, and `deepseek docs sync` refreshes the snapshot."),
    ]),
    body="""
<h1>News</h1>
<p class="lede">What is changing in the DeepSeek API, and what it does to the
cost of a call. Curated from official announcements and checked against the
live API where that is possible; the in-terminal feed is
<code>ds docs changelog</code>.</p>

<h2 id="holidays-off-peak">2026-09-29 &middot; Chinese public holidays are off-peak, all day<span class="chip warn">not in the changelog</span></h2>
<p>A weekday that is a public holiday in China now bills at the off-peak card
for all 24 hours. The next one is <strong>New Year's Day, Friday 1 January
2027</strong>: off-peak runs from 10:00 UTC on Thursday 31 December to 01:00
UTC on Monday 4 January. The longest is Spring Festival, ten and a half days
from 10:00 UTC on 4 February.</p>
<p>Like the <a href="#weekends-off-peak">weekend rule</a>, it arrived in the
footnote of the <a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a>
page and nowhere else. Our <a href="https://github.com/thevibeworks/deepseek-docs">docs
mirror</a> has the page without it on 2026-09-18 and with it on 2026-09-29:</p>
<blockquote><p>Peak hours are 01:00 - 04:00 and 06:00 - 10:00 UTC, Monday
through Friday, excluding Chinese public holidays. All other hours are off-peak,
including weekends and Chinese public holidays in full.</p></blockquote>
<p>DeepSeek does not say which calendar it bills by. We read it as the State
Council's yearly notice, days off in lieu included; the
<a href="{{root}}pricing/#holidays">pricing page</a> lists the dates for 2027.
<code>ds pricing</code> and the cost estimates follow it, and calls already in
your ledger from National Day 2026 are repriced.</p>

<h2 id="flash-default">2026-09-18 &middot; deepseek-flash everywhere, and web search is gone<span class="chip warn">removed upstream</span></h2>
<p>This project now defaults to <code>deepseek-flash</code> everywhere: the
CLI, the <a href="{{root}}playground/">playground</a>, and the free tier at
<a href="https://freeseek.1lm.io">freeseek.1lm.io</a>, which serves
<code>deepseek-flash</code> and treats the retired flash names as the same
model. DeepSeek's changelog puts V4.1 Flash ahead of V4-Pro-0813 on most of
the benchmarks both charts name, at about a quarter of pro's input price; the
<a href="{{root}}bench/#v41-flash">bench page</a> has the numbers.
<code>deepseek-v4-pro</code> stays one flag away and correctly priced.</p>
<p>Server-side web search is gone. DeepSeek removed the
<code>web_search</code> tool from the Responses API on 2026-09-10; the
<a href="{{docs}}/guides/responses_api">Responses API guide</a> now lists it
among the built-in tools that are ignored. The request is still accepted,
which is what makes it dangerous: a probe on 2026-09-18 billed 21 input
tokens, where one search request used to bill about 40,000, and the answer
came from memory. So <code>ds respond --web-search</code> now fails with that
reason and sends nothing, and the free tier refuses the tool and has dropped
its three-a-day search ration.</p>

<h2 id="v41-flash">2026-09-10 &middot; V4.1 Flash, on a cheaper card<span class="chip">price cut</span></h2>
<p>DeepSeek-V4.1-Flash is on the API as <code>deepseek-flash</code>, with
native image input. V4 Flash and V4 Flash Vision Exp are retired; their names,
<code>deepseek-v4-flash</code> and <code>deepseek-v4-flash-vision-exp</code>,
still work, are served by V4.1 Flash, and bill at the Flash price.
<code>GET /models</code> now lists exactly two ids: <code>deepseek-flash</code>
and <code>deepseek-v4-pro</code>.</p>
<p>The Flash card came down on every item. Off-peak, per 1M tokens, with peak
still exactly double:</p>
<div class="tablewrap">
<table>
<thead><tr><th>Per 1M tokens, off-peak</th><th class="num">V4 flash, until 2026-09-10</th><th class="num">deepseek-flash, from 2026-09-10</th><th class="num">change</th></tr></thead>
<tbody>
<tr><td>input, cache hit</td><td class="num">$0.007 (&yen;0.05)</td><td class="num">$0.003 (&yen;0.02)</td><td class="num">&minus;57%</td></tr>
<tr><td>input, cache miss</td><td class="num">$0.22 (&yen;1.5)</td><td class="num">$0.15 (&yen;1)</td><td class="num">&minus;32%</td></tr>
<tr><td>output</td><td class="num">$0.66 (&yen;4.5)</td><td class="num">$0.60 (&yen;4)</td><td class="num">&minus;9%</td></tr>
</tbody>
</table>
</div>
<p>The cut is deepest on the cheapest token, the mirror image of August: a
cache hit on flash is back to 1/50th of a miss, where the flat card had it.
Pro's card did not move, and DeepSeek says it will "continue providing API
services for DeepSeek V4 Pro after September 14, 2026, with the billing method
remaining unchanged." The peak windows and the weekend rule are unchanged
too.</p>
<p>The changelog dates the release and not the price change; the
<a href="https://api-docs.deepseek.com/news/news260910">release note</a>
does: 04:00 UTC on 2026-09-10. <code>ds pricing</code> and the cost
estimates switch cards at that instant. Until 2026-09-18 they used an
inferred 11:00 UTC, bracketed by our docs mirror's fetches of the old and
new cards. The
<a href="{{root}}pricing/#after">pricing page</a> has both cards.</p>

<h2 id="weekends-off-peak">2026-08-22 &middot; weekends are off-peak, all day<span class="chip warn">not in the changelog</span></h2>
<p>From <strong>16:00 UTC on 2026-08-22</strong> &ndash; 00:00 Beijing on
Sunday 23 August &ndash; a Saturday or Sunday bills at the off-peak card for
all 24 hours. Peak drops from <strong>49 hours a week to 35</strong>.</p>
<p>The weekend is the <strong>Beijing</strong> Saturday and Sunday, which
matters more than it sounds: the weekend turns over at 16:00 UTC, so a Friday
evening in Europe or a Friday morning in California is already Saturday
upstream, and already cheap.</p>
<p>This is the first pricing change DeepSeek has made without a changelog
entry. It appeared in the footnote of the
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a>
page for a few days before it took effect, and the live page now carries only
the settled rule &ndash; so the announcement itself exists nowhere on
api-docs.deepseek.com today. Verbatim, from the
<a href="https://web.archive.org/web/20260822141620/https://api-docs.deepseek.com/quick_start/pricing/">archived
copy of 2026-08-22 14:16 UTC</a>:</p>
<blockquote><p>Effective 00:00 (Beijing Time) on Sunday, August 23, 2026, we
will adjust our peak/off-peak billing rules, with off-peak rates applying
throughout the day on weekends (Saturdays and Sundays, Beijing Time).</p></blockquote>
<p>Worth stating plainly because a cost estimator that reads only the hour is
now <strong>wrong by 2&times; for 14 hours of every week</strong>, and reports
peak while the account is being charged half. If you vendored a 24-hour
schedule from anywhere &ndash; including from us &ndash; it needs a day axis.
<code>ds pricing</code> and this site were both fixed on 2026-08-24.</p>
<p class="small">The rate card itself did not move. Only the clock did.</p>

<h2 id="v4-flash-vision">2026-08-21 &middot; deepseek-v4-flash-vision-exp<span class="chip">experimental</span></h2>
<p>An experimental multimodal variant, reachable by setting
<code>model=deepseek-v4-flash-vision-exp</code>. It takes image input, and
images are converted to tokens by their dimensions and billed as ordinary
input tokens alongside your text.</p>
<p>It bills at <strong>exactly the deepseek-v4-flash rates</strong>, in both
currencies and every bucket: $0.007 / $0.22 / $0.66 off-peak and
$0.014 / $0.44 / $1.32 at peak, per 1M tokens. Same 1M context, same 384K max
output, same 2500 concurrency as flash. The one capability it drops is
<strong>FIM completion</strong>, which flash and pro both support in
non-thinking mode.</p>
<p>DeepSeek reports it as on par with flash on pure text and a large jump on
agent benchmarks that need vision &ndash; Chartography 64.3, ZeroBench
(pass@5) 35.0, DSBench-Hard 63.6 &ndash; putting its multimodal agent
ability, in their framing, close to Opus-4.8. Those are the vendor's numbers,
not ours; we have not run them.</p>
<p>Because it shipped <em>after</em> the 2026-08-16 switchover it has no flat
card, so there is nothing to reprice for it before that date. It was retired
on 2026-09-10; the name still works and bills as <code>deepseek-flash</code>.</p>

<h2 id="repricing-live">2026-08-16 &middot; the repricing is live<span class="chip warn">confirmed against a bill</span></h2>
<p>It landed on schedule. At <strong>16:00 UTC on 2026-08-16</strong> &ndash;
midnight in Beijing &ndash; DeepSeek's peak/off-peak card took effect, and
the <a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a> page no
longer carries the flat card at all: the old figures are deleted, and the
footnote that used to say the new prices &ldquo;take effect at 16:00 UTC on
August 16&rdquo; now simply describes how billing works. Both the English
and Chinese editions read the same way.</p>

<div class="tablewrap">
<table>
<thead><tr><th>Per 1M tokens</th><th class="num">v4-flash</th><th class="num">v4-pro</th></tr></thead>
<tbody>
<tr><td>input, cache hit</td><td class="num">$0.007 / $0.014</td><td class="num">$0.022 / $0.044</td></tr>
<tr><td>input, cache miss</td><td class="num">$0.22 / $0.44</td><td class="num">$0.66 / $1.32</td></tr>
<tr><td>output</td><td class="num">$0.66 / $1.32</td><td class="num">$1.98 / $3.96</td></tr>
</tbody>
</table>
</div>
<p class="small">Cells read <strong>off-peak / peak</strong>. Peak hours are
01:00&ndash;04:00 and 06:00&ndash;10:00 UTC, <strong>Monday to Friday</strong>
&ndash; 09:00&ndash;12:00 and 14:00&ndash;18:00 Beijing, seven hours a
weekday &ndash; and every other hour, plus the whole weekend and every
<a href="#holidays-off-peak">Chinese public holiday</a>, is off-peak at
half the peak rate. <em>Peak ran seven days a week until 2026-08-22; see
<a href="#weekends-off-peak">weekends are off-peak</a> above.</em> In RMB,
pro is
&yen;0.15 / &yen;4.5 / &yen;13.5 off-peak and &yen;0.3 / &yen;9 / &yen;27 at
peak.</p>
<p class="small">Against the flat card of 2026-08-02, off-peak / peak:
pro is <strong>6x / 12x</strong> on cached input, 1.5x / 3x on cache-miss
input and 2.3x / 4.6x on output. Flash is 2.5x / 5x, 1.6x / 3.1x and
2.4x / 4.7x.</p>

<h3>Read the increase where it actually bites</h3>
<p>The headline &ldquo;up to 3x&rdquo; is the cache-miss number, and it is the
least interesting one. <strong>The steep rise is on pro's cached input: 12x
at peak, 6x off-peak.</strong> That is the token DeepSeek was famous for
pricing at almost nothing, and it is the token an agent sends most of &ndash;
every replayed system prompt, every re-sent file, every turn of a long tool
loop. A pro workload built on a 99%-cache-hit prefix does not see a 3x bill;
it sees something much closer to 12x. The cheapest thing on the menu went up
the most.</p>
<p>Note that this one is pro-specific. Flash's cached input rose 2.5x
off-peak and 5x at peak, so the two models' cache rates have converged:
pro's cached token used to cost 1.3x flash's and now costs 3.1x it. If you
were on pro mainly because replayed context was almost free there, that
particular reason just got much weaker.</p>
<p>The cache is still the biggest lever, just a shorter one: a cached input
token now costs about <strong>1/30th</strong> of a miss, where it was 1/50th
on flash and 1/120th on pro. Structuring a prompt so the stable part comes
first is worth up to 30x; moving the same work off-peak is worth 2x. Do both,
in that order.</p>

<h3>We checked the bill, not just the page</h3>
<p>A docs page can update before a billing system does, so this is measured.
On 2026-08-17, in an off-peak window, one <code>deepseek-v4-pro</code> call
with <strong>188,542 cache-miss input tokens</strong> settled against a real
RMB account at <strong>0.84 CNY</strong> &ndash; that is 4.46 CNY per 1M
against the published off-peak 4.5, where the old flat card would have made
it 3.0. Settlement lags the call by a minute or two and arrives in steps, so
poll the balance rather than reading it once.</p>
<p class="small">One more detail for anyone reconciling the two cards: the USD
figures are the RMB ones converted at a single rate of <strong>6.818</strong>
(it was 6.897 before), with flash's cache-hit cell rounded down &ndash;
&yen;0.05 at 6.818 is $0.00733, published as $0.007.</p>

<h3>What it changes here: nothing you have to do</h3>
<p>The switch was <a href="#repricing">encoded when it was announced</a> and
gated on its instant, so estimates started using the new card by themselves.
<code>ds pricing</code> names the period you are in right now and when it
next changes; <code>ds models</code> prints the rate in force beside the
model list; the <a href="{{root}}cost/#ledger">ledger</a> keeps token counts
rather than dollars, so calls made either side of the flip reprice under the
card that was actually real. The embedded docs corpus has been refreshed, so
<code>ds docs show quick_start/pricing</code> is the new page offline.</p>
<p>The one habit worth adopting: <strong>stop quoting a DeepSeek price
without naming the period.</strong> There is no longer a single number to
quote, and the difference is a factor of two.</p>

<h2 id="repricing">2026-08-13 &middot; the price rise has its date and its numbers<span class="chip ok">took effect 2026-08-16</span></h2>
<!-- claim:historical -->
<p>The other shoe drops. Alongside the V4-Pro GA release, DeepSeek's
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a> page now
carries the repricing that the <a href="#price-rise">August 6 notice</a>
promised and the <a href="#peak-pricing">June peak-hour policy</a>
sketched, and this time it is dated: <strong>at 16:00 UTC on 2026-08-16
the API moves to peak/off-peak billing</strong>. Peak hours are
01:00&ndash;04:00 and 06:00&ndash;10:00 UTC, <em>as announced then</em>
every day of the week &ndash; the boundaries are defined in UTC &ndash; at
twice the off-peak rate; every other hour is off-peak. (Weekends came off
the peak calendar nine days later; see
<a href="#weekends-off-peak">weekends are off-peak</a>.)</p>
<p>The multiplier is the June policy's, but the base card is new and
higher. Off-peak is not a discount on today's prices: a flash cache-miss
input token goes from $0.14 to $0.22 per 1M in the <em>cheapest</em> hour,
and to $0.44 in peak. The full schedule and both cards are on the
<a href="{{root}}pricing/">pricing page</a>, which also reads your clock
and names the period you are in.</p>
<p><strong>What it changes here: the switch is encoded, not guessed.</strong>
Estimates price every call with the card in force at the moment it is made
&ndash; the flat card of 2026-08-02 until the effective instant, peak/off-peak
after, never early. <code>ds pricing</code> prints the period in effect
right now with local, UTC and Beijing time, and the
<a href="{{root}}cost/#ledger">ledger</a> stores token counts, not dollars,
so history can be repriced under any card.</p>

<h2 id="dsh">2026-08-13 &middot; DeepSeek ships dsh, its own agent harness</h2>
<p>DeepSeek released <strong>DeepSeek Harness</strong>:
<a href="https://github.com/deepseek-ai/deepseek-harness">deepseek-ai/deepseek-harness</a>
on GitHub, <code>@deepseek-ai/dsh</code> on npm, <code>dsh</code> in the
shell, MIT. It is a developer preview and says so in capitals &ndash;
&ldquo;THERE WILL BE COMPATIBILITY-BREAKING CHANGES&rdquo; &ndash; and the
architecture is the pitch: everything is a plugin, on the
<a href="https://github.com/cordiverse/cordis">Cordis</a> runtime. One
command starts it:</p>
<pre><code>npx @deepseek-ai/dsh web     # Web UI at http://127.0.0.1:3080</code></pre>

<h3>The ecosystem is delegated, deliberately</h3>
<p>The document worth reading twice is
<a href="https://github.com/deepseek-ai/deepseek-harness/blob/main/CONTRIBUTING.md">CONTRIBUTING.md</a>.
The official repository takes no external pull requests (&ldquo;we are
sorry that we cannot accept external pull requests at the moment&rdquo;),
and there is no plugin marketplace and no registry. Discovery is a GitHub
topic: tag your repository
<a href="https://github.com/topics/dsh-plugin"><code>dsh-plugin</code></a>
and that is the catalogue. DeepSeek's framing of its own repo: &ldquo;an
idea, an official showcase, and a source of inspiration, but not a
mandate&rdquo;. The ecosystem's official badge is shields.io in the brand
blue, <code>#4D6BFE</code>:</p>
<p><img src="https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&amp;logo=deepseek&amp;logoColor=white" alt="powered by dsh: the official shields.io badge in DeepSeek brand blue #4D6BFE" width="106" height="20" loading="lazy"></p>

<h3>dsh skills are Claude Code skills</h3>
<p>dsh skills are <code>SKILL.md</code> directory bundles, the format
Anthropic's agent skills established, and the local provider reads them
from <code>&lt;project&gt;/.agents/skills</code> and
<code>~/.agents/skills</code> as well as its own <code>.dsh/skills</code>
roots. A skill already written for Claude Code drops in front of dsh
unchanged &ndash; including <a href="{{repo}}/blob/main/skill/SKILL.md">this
CLI's own skill</a>, which teaches any harness to drive
<code>deepseek</code> for key checks, cost accounting and offline docs.
That is also the honest one-line comparison with Claude Code:
dsh is the model vendor's own harness, open source and plugin-first, with
the batteries left to the community rather than included.</p>

<h3 id="dsh-vs-cli">Is dsh the same as deepseek-cli? No</h3>
<p>Different layer, same API. <strong>dsh is the agent harness</strong>: it
runs the loop, executes the tool calls, manages plugins and sessions, and
serves a UI. <strong>deepseek-cli is the API client</strong>: it sends one
request in any of DeepSeek's <a href="{{root}}formats/">four wire
formats</a>, prints the response and what it cost, and carries DeepSeek's
API documentation in the binary. This tool deliberately does not execute
tool calls and is not becoming a harness &ndash; that line is a
<a href="{{repo}}/blob/main/TASTE.md">recorded decision</a>, and it just
got easier to hold, because the official answer to &ldquo;run an agent on
DeepSeek&rdquo; now exists.</p>
<p><strong>What it changes here: nothing in the tool.</strong> The pairing
writes itself: dsh runs the agent, and this CLI is what you reach for
underneath it &ndash; <code>ds check</code> when a key misbehaves,
<code>ds tokens</code> and the <a href="{{root}}cost/">ledger</a> to price
a workload, <code>ds docs ask</code> when you need the API's own text
rather than a model's memory of it.</p>

<h2 id="field-reports">2026-08-13 &middot; V4-Pro in the field: what practitioners report</h2>
<p>The <a href="{{root}}bench/">launch table</a> is DeepSeek's own. This is what
people running <code>deepseek-v4-pro-0813</code> in real harnesses said in the
first day, mostly in the
<a href="https://news.ycombinator.com/item?id=49274600">Hacker News launch
thread</a> (900+ points). It is anecdote, not measurement, but it is consistent
anecdote, and it lines up with the sober reading on the bench page.</p>

<h3>Pro thinks less and says less than Flash</h3>
<p>The clearest repeated observation is the split between the two models. One
reviewer running both through OpenRouter in a pi harness put it plainly: Flash
<q>makes a lot more initial mistakes, and then has to re-check stuff, and
produces much more output compared to Pro &hellip; the output volume is often 5x
more &hellip; saying something wrong &hellip; and then &lsquo;Wait, let me
re-check:&rsquo;</q> before it lands on the right answer
(<a href="https://news.ycombinator.com/item?id=49275429">pixelesque</a>). Pro
reaches the conclusion more directly. If you are paying for output tokens and
wall-clock, that difference is the argument for Pro on the hard steps and Flash
on the bounded ones, which is the <a href="{{root}}bench/#practice">route-by-role</a>
advice from the other direction.</p>

<h3>The benchmarks and a real task disagree, and the harness is why</h3>
<p>The most useful counterweight was a like-for-like test: scan a repo and
produce a single <code>docker-compose</code> to deploy behind Caddy, with
wildcard certs provisioned outside, some ports already taken, and Postgres
built in. Run on <code>deepseek-v4-pro-0813</code> and on
<code>gpt-5.6-terra-high</code>, the verdict was <q>this one had few issues.
terra: none</q>, with the note that the gap opens up as the project stops being
simple (<a href="https://news.ycombinator.com/item?id=49276546">freakynit</a>,
<a href="https://news.ycombinator.com/item?id=49276751">repro</a>). The
immediate reply from another user was the load-bearing caveat:
<q>DS V4 is harness sensitive</q>
(<a href="https://news.ycombinator.com/item?id=49276768">scrlk</a>). A score is a
model plus a harness, and a cheap model with a good harness (self-verification
tools, an <code>AGENTS.md</code> it rereads) closes a lot of the gap the raw
number shows.</p>

<h3>The economics are the story, but only if you cache right</h3>
<p>This is where the field agrees with the <a href="{{root}}bench/#kill-line">kill
line</a>. One practitioner built a cost simulation from their own pi sessions
and found that once caching is counted, <code>deepseek-v4-pro</code> comes out
<em>cheaper</em> than <code>gpt-5.6-luna</code>, on the strength of the cache-read
price (<a href="https://news.ycombinator.com/item?id=49277160">taosx</a>). The
catch, stated bluntly by another: a 50% cache-hit rate is a misconfigured
harness, an agentic loop should see 99%+, and DeepSeek's cache pricing is low
enough that you should <q>never change history &hellip; even more so with deepseek
because their cache hit pricing is so low</q> (no stripping old thinking tokens,
no rewriting tool results to save context)
(<a href="https://news.ycombinator.com/item?id=49280319">p1necone</a>). The
cache-hit lever on the <a href="{{root}}cost/">cost page</a> is only real if the
prefix actually stays put.</p>
<p class="small"><strong>Read this with the date in mind.</strong> These
reports were written against the flat card, when pro's cache-read price was
138x below GPT-5.6 Sol's. <a href="#repricing-live">The 2026-08-16
repricing</a> raised exactly that number &ndash; 6x off-peak, 12x at peak
&ndash; leaving the edge at 23x/11x. The advice holds: keep the prefix
stable, never rewrite history. The cost simulations that concluded pro comes
out cheaper do not automatically hold, and are worth re-running.</p>

<h3>Against the other open models</h3>
<p>On GLM-5.2, one report from OpenCode work on an old Unix-clone codebase:
<q>GLM ended up being far slower, and far more expensive, for approximately the
same results &hellip; There was never a problem that GLM could solve that DS
couldn't solve, faster, and significantly cheaper</q>, with the honest coda that
DS <q>isn't as good as GPT or Claude &hellip; but it's fast, and pretty darned
effective</q> (<a href="https://news.ycombinator.com/item?id=49276824">spijdar</a>,
who also runs a 3-bit quant locally at ~15 tok/s). Against Qwen3.8-max, released
the same day, the read was comparable capability at much lower price, with no
reason to reach for Qwen unless you need vision
(<a href="https://news.ycombinator.com/item?id=49275709">parsimo2010</a>).</p>

<h3>The trust question: is the endpoint even serving the real model?</h3>
<p>One thread ties straight to the entry below. An open-weights user asked to be
able to <q>prove to me &hellip; that this output was generated by FP8 DeepSeek V4
Pro 0813. Not some cheaper quantization</q>
(<a href="https://news.ycombinator.com/item?id=49277965">Phemist</a>), and others
noted they pin to a single provider for deepseek specifically. The model will
not tell you which checkpoint or precision it is, and its self-description is
worthless for it. The signals that hold up are the ones you can check without
asking it: the endpoint's model list and the docs version cell, which is exactly
the point of the <a href="#no-rollback">rollback question</a> below.</p>

<h3>The bottom line from the field</h3>
<p>It matches the bench page. V4-Pro-0813 sits in the frontier-adjacent cluster,
not clear of it; a stronger closed model still lands the hardest task in fewer
turns; and the reason to run it anyway is that cheap cached input makes retries,
review passes and parallel workers affordable. Route by role, keep the prefix
stable, and measure successful-task cost rather than the per-token price or the
launch chart.</p>

<h2 id="no-rollback">2026-08-13 &middot; No, V4-Pro did not roll back</h2>
<p>Ask <code>deepseek-v4-pro</code> what model it is and it may tell you it is
GPT-4o. A model that answers with a competitor's name looks like a swap, and
the question came up: did the 0813 GA get pulled and replaced with something
older? Short answer, no. The build behind <code>deepseek-v4-pro</code> is still
<strong>DeepSeek-V4-Pro-0813</strong>.</p>
<figure class="shot">
<a href="deepseek-v4-pro-0813-still-live-2026-08-13.jpg">
<img src="deepseek-v4-pro-0813-still-live-2026-08-13.jpg"
     alt="DeepSeek's Models &amp; Pricing docs page captured on 2026-08-13: the Model Details table still lists MODEL VERSION DeepSeek-V4-Flash-0731 and DeepSeek-V4-Pro-0813, with 1M context and 384K max output unchanged."
     width="1400" height="1000" loading="lazy"></a>
<figcaption>The Models &amp; Pricing page on 2026-08-13. The version cell still
reads DeepSeek-V4-Pro-0813, and the page has not been edited since it changed
on 2026-08-12. Click for full size.</figcaption>
</figure>
<p>The record is consistent on every side that can actually be checked. The
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing</a> version cell
still reads DeepSeek-V4-Pro-0813 (the page's last-modified date is 2026-08-12,
the GA day, and it has not moved since). The API still serves
<code>deepseek-v4-pro</code>. Third-party hosts that mirror the build, OpenRouter
and NanoGPT among them, list 0813. The change log carries no rollback. Nothing
was withdrawn.</p>
<p>So why does it say GPT-4o? Because a language model does not know its own
name or its training date. Asked to state its version with nothing to look at,
<code>deepseek-v4-pro</code> answers differently on different samples:</p>
<div class="term">
<div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span><span class="title">deepseek-v4-pro: "state only your model name and version"</span></div>
<pre><code>GPT-4o
GPT-4o
DeepSeek-V3-0324
<span class="c"># and flash, asked the same, answered: Qwen/Qwen2.5-7B-Instruct</span></code></pre>
</div>
<p>That is the model repeating identities from its training data, not reporting
what it was deployed as. It is not a version signal and never was, on any
model. The signal that is real is the one nobody has to imagine: the docs
version cell and the model list. <code>ds docs show quick_start/pricing</code>
prints that same table offline, and <code>ds models</code> lists what the
endpoint serves. Neither asks the model to introspect, which is exactly why the
CLI carries the documentation inside the binary: the answer to &ldquo;what am I
calling&rdquo; should not depend on the model's memory of itself.</p>

<h2 id="v4-pro">2026-08-12 &middot; V4-Pro official release (0813)</h2>
<p>The preview is over. The
<a href="{{docs}}/quick_start/pricing">Models &amp; Pricing page</a> now lists
the model version as <strong>DeepSeek-V4-Pro-0813</strong> &ndash; a quiet
table-cell change, no news post upstream. The model ID stays
<code>deepseek-v4-pro</code>, the specs stay 1M context and 384K max output,
and the rate card stays where it has been since 2026-08-02.</p>
<figure class="shot">
<a href="deepseek-v4-pro-0813-models-pricing-2026-08-12.jpg">
<img src="deepseek-v4-pro-0813-models-pricing-2026-08-12.jpg"
     alt="DeepSeek's Models &amp; Pricing docs page: in the Model Details table, the MODEL VERSION cell for deepseek-v4-pro reads DeepSeek-V4-Pro-0813, circled in red, next to DeepSeek-V4-Flash-0731; the surrounding rows still show 1M context length and 384K max output."
     width="1600" height="1473" loading="lazy"></a>
<figcaption>The Models &amp; Pricing page as captured on 2026-08-12 &ndash;
the circled version cell is the entire announcement, and the primary source
for this entry. Click for full size.</figcaption>
</figure>
<p>What changed is the checkpoint. Like Flash's 0731 release, the GA build is
re-post-trained for agent work; DeepSeek's launch-day numbers circulating in
the community put Terminal-Bench 2.1 at ~87.9 (preview: 72.1), DeepSWE at
~62.7 (preview: 12.8) and Toolathlon-Verified at ~74.1 (preview: 55.9).
Jumps that size are post-training and harness work, not a new base model
&ndash; and none of them are independently verified yet, so treat the
preview numbers as the floor and these as the claim.</p>
<p><strong>What it changes here: nothing to do.</strong> Anything already
sending <code>deepseek-v4-pro</code> &ndash; <code>ds chat -m
deepseek-v4-pro</code>, the <code>claude-opus-*</code> remap on the
<a href="{{root}}formats/">Anthropic format</a> &ndash; has been on the new
checkpoint since the cell changed. Same price, stronger model; the
<a href="{{root}}cost/">estimates</a> already price it correctly.</p>

<h2 id="price-rise">2026-08-06 &middot; a broad price rise is coming<span class="chip ok">resolved 2026-08-13</span></h2>
<p><strong>Update:</strong> this is no longer a rumour with a direction.
On 2026-08-13 DeepSeek published <a href="#repricing">the new card and the
date</a>: peak/off-peak billing from 2026-08-16 16:00 UTC. The entry below
stands as it was written, as the record of the announcement.</p>
<p>DeepSeek posted a notice in the
<a href="https://platform.deepseek.com/">platform console</a>: all API
services will be repriced &ldquo;in the near term&rdquo;, and the increase is
expected to be substantial. Developers are advised to plan call volume and
keep top-ups sized to what they will actually use. The final schedule and the
new numbers are &ldquo;subject to the official announcement&rdquo; &ndash; and
as of this page's build there is none.</p>
<p>The notice appears in the console rather than on the docs site, so it is
easy to miss from code. It was
<a href="https://finance.sina.com.cn/tech/roll/2026-08-06/doc-inimivft0773504.shtml">widely
reported</a> on 2026-08-06 Beijing time.</p>
<p>The same notice went out by email to API account holders the same day,
bilingual and unambiguous about the direction. The email adds one thing
the console banner does not: continuing to use the service after the
adjustment counts as accepting it, and the offered alternative is
cancelling and applying for a refund. Received and archived here as the
primary source:</p>
<figure class="shot">
<a href="deepseek-api-billing-adjustment-email-2026-08-06.jpg">
<img src="deepseek-api-billing-adjustment-email-2026-08-06.jpg"
     alt="DeepSeek's bilingual email, subject 'DeepSeek API Billing Adjustment Announcement': the overall pricing for DeepSeek API services will rise in the near future with a significant increase expected, the specific plan subject to official notice; continued use after the adjustment counts as acceptance, otherwise users may cancel and apply for a refund."
     width="1840" height="2470" loading="lazy"></a>
<figcaption>DeepSeek's billing-adjustment announcement as emailed to API
users on 2026-08-06 &ndash; click for full size.</figcaption>
</figure>
<p><strong>What it changes here: nothing, yet.</strong> The
<a href="{{root}}cost/">cost page</a> and <code>ds models</code> price from
the published card of 2026-08-02 until DeepSeek publishes a new one. The
<a href="{{root}}cost/#ledger">ledger</a> stores exact token counts rather
than prices, deliberately &ndash; when the card changes, every historical
call can be repriced under it.</p>

<h2 id="peak-pricing">announced 2026-06-29 &middot; 2&times; during peak hours<span class="chip ok">dated 2026-08-13</span></h2>
<!-- claim:historical -->
<p><strong>Update:</strong> the date exists now, and one detail below did
not survive it. <a href="#repricing">The 2026-08-13 announcement</a> keeps
the 2&times; multiplier and the same windows but puts them on a new, higher
base card &ndash; so &ldquo;off-peak, the current card stands&rdquo; is no
longer true. Effective 2026-08-16 16:00 UTC; the
<a href="{{root}}pricing/">pricing page</a> has the numbers.</p>
<p>The pricing page has carried this since late June: the API will move to
peak/off-peak pricing, with every billing item &ndash; input, cached input,
output &ndash; costing <strong>2&times; the regular price during peak
hours</strong>. Off-peak, the current card stands.</p>
<div class="tablewrap">
<table>
<thead><tr><th>Window</th><th>Beijing (UTC+8)</th><th>UTC</th><th class="num">Multiplier</th></tr></thead>
<tbody>
<tr><td>peak</td><td>09:00&ndash;12:00</td><td>01:00&ndash;04:00</td><td class="num">2&times;</td></tr>
<tr><td>peak</td><td>14:00&ndash;18:00</td><td>06:00&ndash;10:00</td><td class="num">2&times;</td></tr>
<tr><td>off-peak</td><td>everything else</td><td>everything else</td><td class="num">1&times;</td></tr>
</tbody>
</table>
</div>
<p>The effective date is still &ldquo;subject to the official
announcement&rdquo;. This CLI deliberately does not apply the multiplier to
its estimates before that date exists &ndash; doubling every figure on a
guess would be inventing data. The day it is real, the ledger's stored token
counts make the switch a repricing, not a migration.</p>
<p>Two practical notes. First, the <a href="{{root}}cost/#cache">context
cache</a> discount is 50&times;; the peak multiplier is 2&times;. Prompt
structure will still dominate your bill. Second, if batch work can move,
move it &ndash; the off-peak window covers the whole European and American
working day.</p>

<h2 id="v4-flash">2026-07-31 &middot; V4-Flash official release</h2>
<p>The official DeepSeek-V4-Flash API entered public beta: same model name,
same calling convention, re-post-trained weights with substantially stronger
agent behaviour &ndash; DeepSeek's published numbers have it ahead of
V4-Pro-Preview on Terminal Bench, DeepSWE and the rest of the agent suite.
It natively speaks the <a href="{{root}}formats/">Responses format</a> and is
explicitly adapted for Codex. The official V4-Pro release &ldquo;will follow
soon&rdquo;.</p>

<h2 id="v4">2026-04-24 &middot; V4 arrives, the old names leave</h2>
<!-- claim:historical -->
<p><code>deepseek-v4-pro</code> and <code>deepseek-v4-flash</code> became the
API's two models, served through both the OpenAI and Anthropic interfaces.
The legacy names <code>deepseek-chat</code> and <code>deepseek-reasoner</code>
were aliased to flash for a grace period and retired on
<strong>2026-07-24</strong> &ndash; anything still sending them gets an
error, not a quiet remap.</p>

<h2 id="watch">Watching this without watching this page</h2>
<p>This page is curated, not generated, so it carries what matters and skips
what does not. The complete feed:</p>
<pre><code>ds docs changelog     # DeepSeek's own change log, in the terminal, offline
ds docs sync          # refresh the snapshot the binary carries
ds models             # the rate card the estimates use, next to the live model list
ds pricing            # the time-of-day schedule and the billing period right now</code></pre>
<p>Upstream: the official <a href="{{docs}}/updates">change log</a> and
<a href="{{docs}}/quick_start/pricing">pricing page</a>, and
<a href="https://status.deepseek.com/">status.deepseek.com</a> for incidents.</p>
""",
))

PAGES.append(dict(
    slug="agents/",
    crumb="agents",
    title="deepseek-cli for agents and scripts: the output contract",
    description="How to drive the deepseek CLI from code: stdout/stderr split, unwrapped --json responses, per-format JSON shapes, meaningful exit codes, retry semantics, and a drop-in agent skill.",
    keywords="deepseek cli scripting, deepseek cli json output, deepseek agent skill, deepseek cli exit codes, llm cli automation, deepseek jq",
    jsonld=tech_article("deepseek-cli for agents and scripts", "The scripting contract for the deepseek CLI.", "agents/"),
    body="""
<h1>For agents</h1>
<p class="lede">Built to be driven by other programs. The contract below is
stable and tested; the same text ships in the repo as
<a href="{{repo}}/blob/main/AGENTS.md">AGENTS.md</a> and as a drop-in
<a href="{{repo}}/blob/main/skill/SKILL.md">agent skill</a>.</p>

<h2 id="contract">The output contract</h2>
<ul>
<li><strong>stdout is data.</strong> The answer text, or with
<code>--json</code> the API's own response body.</li>
<li><strong>stderr is status.</strong> Chain of thought, the usage line,
truncation warnings, verbose HTTP, errors.</li>
<li><code>ds chat "..." &gt; answer.txt</code> writes the answer and nothing
else.</li>
</ul>

<h2 id="json">--json is not wrapped</h2>
<p><code>--json</code> prints the API's response byte-for-byte: no envelope, no
injected fields. jq recipes written against the OpenAI or Anthropic APIs keep
working unchanged.</p>
<pre><code>ds chat "..." --json | jq -r '.choices[0].message.content'
ds chat "..." --jq '.usage'
ds models --json | jq -r '.data[].id'</code></pre>
<p>Cost deliberately does not appear there &ndash; it would have meant wrapping
the response. It goes to stderr and to the
<a href="{{root}}cost/">ledger</a> instead.</p>

<h2 id="shapes">Response shapes</h2>
<p>From the API, so they are the documented DeepSeek shapes:</p>
<pre><code>chat       {"id","object","created","model",
            "choices":[{"message":{"content","reasoning_content","tool_calls"},
                        "finish_reason"}],"usage":{...}}
anthropic  {"id","type","role","model","content":[{"type","text"}],
            "stop_reason","usage":{...}}
respond    {"id","object","status","model",
            "output":[{"type","content":[{"type","text"}]}],"usage":{...}}
fim        {"id","object","model","choices":[{"text","finish_reason"}],"usage":{...}}
models     {"object":"list","data":[{"id","object","owned_by"}]}
balance    {"is_available","balance_infos":[{"currency","total_balance",...}]}</code></pre>
<p>Computed locally, not from the API:</p>
<pre><code>usage      {"since","total":{...},"by_model":{...},"by_api":{...}}
check      {"base_url","key_set","ok",
            "probes":[{"name","path","ok","detail","error","ms"}]}
session ls [{"name","model","turns","updated","bytes"}]</code></pre>
<p>Note that usage field names differ per format, exactly as the API sends
them. See <a href="{{root}}formats/#tokens">the token-accounting trap</a>.</p>

<h2 id="exit">Exit codes carry meaning</h2>
<pre><code>0   success
1   error            read stderr
2   auth             key missing or rejected  &rarr; do not retry
3   no balance       top up                   &rarr; do not retry
4   rate limited     back off, then retry
130 interrupted</code></pre>
<p>Transport failures and 429/5xx are already retried internally with
exponential backoff, honouring <code>Retry-After</code>. A non-zero exit means
your own retry loop probably will not help either. Requests that reached the
model are never retried &ndash; a second call would be billed twice.</p>

<h2 id="preflight">Preflight</h2>
<pre><code>ds check --json
# {"base_url":"...","key_set":true,"probes":[...],"ok":true}</code></pre>
<p>One command, six endpoints, a fraction of a cent. If <code>ok</code> is
false, read <code>probes[].error</code>.</p>

<h2 id="errors">Errors say what to do</h2>
<pre><code>$ ds chat hi
Error: Insufficient Balance (HTTP 402)
  out of balance: deepseek balance &ndash; top up at https://platform.deepseek.com/top_up</code></pre>

<h2 id="quiet">Quiet mode</h2>
<pre><code>ds chat "..." --no-stats --no-ledger --json</code></pre>
<p>Use both when the usage line would pollute captured output, or when a batch
run should not land in the ledger.</p>

<h2 id="skill">As an agent skill</h2>
<p><a href="{{repo}}/blob/main/skill/SKILL.md">skill/SKILL.md</a> ships in every
release archive. It carries the same contract as an operational procedure, with
the rules that matter for autonomous use:</p>
<ul>
<li>Report costs as estimates, never as billed amounts.</li>
<li>Do not retry on exit 2 or 3 &ndash; bring them to the human.</li>
<li>The API is text-only: no images, no documents.</li>
<li>Slow starts of up to ten minutes are normal under load, not a failure.</li>
</ul>
""",
))


PLAYGROUND_BODY = """
<h1>playground</h1>
<p class="lede">The DeepSeek API in a browser, with no API key. Enrolling costs
about a second of CPU and nothing else &ndash; no account, no email, no card.</p>

<div id="pg-enrol" class="pg-enrol">
  <p><strong>What this is.</strong> A gateway run by this project holds a real
  DeepSeek API key and relays your requests, metered and capped. To stop one
  person draining it for everyone, enrolling asks your browser to solve a small
  proof-of-work puzzle. That puzzle is the whole signup.</p>
  <ul class="pg-terms">
    <li><span>model</span> deepseek-flash (V4.1 Flash)</li>
    <li><span>per day</span> 30 requests &middot; 60k input &middot; 20k output tokens</li>
    <li><span>privacy</span> prompts are relayed to DeepSeek and are not stored or
        logged by the gateway; only token counts and cost are recorded</li>
    <li><span>when it runs out</span> <span>the quota resets at 00:00 UTC, and the
        <a href="{{root}}install/">CLI with your own key</a> has no limits at all</span></li>
  </ul>
  <button id="pg-enrolBtn" class="pg-primary" type="button">Enrol this browser</button>
{{turnstile_widget}}  <p id="pg-enrolStatus" class="pg-status" hidden></p>
  <noscript><p class="pg-status">This page needs JavaScript. The
  <a href="{{root}}install/">command-line tool</a> does not:
  <code>deepseek free</code> does the same thing in a shell.</p></noscript>
</div>

<div id="pg-app" class="pg-app" hidden>
  <div class="pg-main">
    <div id="pg-log" class="pg-log term" aria-live="polite" aria-label="Conversation"></div>
    <div id="pg-error" class="pg-error" role="alert" hidden></div>

    <div id="pg-composer" class="pg-composer">
      <div id="pg-chatFields">
        <label class="pg-sr" for="pg-prompt">Message</label>
        <textarea id="pg-prompt" rows="3" placeholder="why is the sky blue&#10;&#10;Enter to send, Shift+Enter for a newline"></textarea>
      </div>
      <div id="pg-fimFields" hidden>
        <label class="pg-sr" for="pg-suffix">Suffix</label>
        <input id="pg-suffix" type="text" placeholder="text after the gap, e.g.     return c">
      </div>
      <div class="pg-actions">
        <button id="pg-send" class="pg-primary" type="button">Send</button>
        <button id="pg-stop" type="button" hidden>Stop</button>
        <button id="pg-clear" type="button">Clear</button>
        <span id="pg-usage" class="pg-usage"></span>
      </div>
    </div>
  </div>

  <aside class="pg-side">
    <h2>request</h2>
    <label for="pg-format">format</label>
    <select id="pg-format">
      <option value="chat">chat &ndash; OpenAI</option>
      <option value="anthropic">anthropic &ndash; Messages</option>
      <option value="responses">responses &ndash; OpenAI Responses</option>
      <option value="fim">fim &ndash; fill in the middle</option>
    </select>
    <p id="pg-formatNote" class="pg-note"></p>

    <label for="pg-think">thinking</label>
    <select id="pg-think">
      <option value="">on (the API's default)</option>
      <option value="off">off</option>
    </select>

    <label for="pg-effort">effort</label>
    <select id="pg-effort">
      <option value="">default</option>
      <option value="minimal">minimal</option>
      <option value="low">low</option>
      <option value="medium">medium</option>
      <option value="high">high</option>
      <option value="max">max</option>
    </select>

    <label for="pg-maxTokens">max tokens</label>
    <input id="pg-maxTokens" type="number" min="1" max="4096" value="1024">

    <label for="pg-temperature">temperature</label>
    <input id="pg-temperature" type="number" min="0" max="2" step="0.1" placeholder="default">

    <label for="pg-system">system prompt</label>
    <textarea id="pg-system" rows="2" placeholder="optional"></textarea>

    <h2>the same thing, in a shell</h2>
    <pre id="pg-command" class="pg-command"></pre>
    <button id="pg-copy" type="button">copy</button>

    <h2>free tier</h2>
    <p id="pg-quota" class="pg-note"></p>
    <label for="pg-gateway">gateway</label>
    <input id="pg-gateway" type="url" spellcheck="false">
    <button id="pg-reset" type="button">Forget this browser's token</button>
  </aside>
</div>

<h2>Why the puzzle</h2>
<p>Because the alternative is a signup form. Every request here spends real
money on a real API key, so something has to stop one script taking the lot.
An account would do it and would also be the thing that stops most people
trying at all &ndash; so instead your browser burns about a second of CPU, once,
and that is the account.</p>
<p>It is not a security boundary and is not pretending to be one. Identities can
be farmed; a daily budget cap cannot be. That cap is what actually protects the
service, which is why the puzzle can stay small enough not to matter to you.
The reasoning is written out in
<a href="{{repo}}/blob/main/gateway/DESIGN.md">gateway/DESIGN.md</a>.</p>

<h2>The command panel is the point</h2>
<p>Whatever you set on the right, the panel shows the <code>deepseek</code>
invocation that does the same thing. Get the request right here, take the line
away with you. Everything on this page works from a terminal, and from a
terminal it also streams to stdout, keeps a usage ledger, and remembers the
conversation.</p>

<pre class="term"><code><span class="c">$</span> go install github.com/thevibeworks/deepseek-cli/cmd/deepseek@latest
<span class="c">$</span> deepseek free
<span class="c">$</span> deepseek chat "why is the sky blue"</code></pre>

<p>The CLI and this page enrol against the same gateway with the same protocol
and get the same quota &ndash; but they are separate implementations of it, in
different languages, pinned to a shared table of test vectors.</p>

<h2>What it will not do</h2>
<ul>
<li><strong>deepseek-v4-pro.</strong> Three times the price. The free tier serves
flash and refuses pro outright rather than quietly downgrading it, because an
answer you attribute to the wrong model is worse than no answer.</li>
<li><strong>Long prompts.</strong> Bodies are capped at 128KB, output at 4K
tokens per call.</li>
<li><strong>Tools.</strong> They are forwarded, but this page does not run them.
Neither does the CLI &ndash; it prints them.</li>
</ul>
<p>All of those limits disappear the moment you use your own key, which costs
about a third of a cent for a thousand ordinary turns. That is the honest pitch:
this exists so you can find out whether the API is worth a key, without needing
one first.</p>
"""

PAGES.append(dict(
    slug="playground/",
    crumb="playground",
    title="DeepSeek playground: try the API with no key",
    description="Use the DeepSeek API in your browser without an API key or a signup. Chat, Anthropic Messages, Responses and FIM formats, streaming, with the equivalent deepseek CLI command shown for every request.",
    keywords="deepseek playground, deepseek api free, deepseek without api key, try deepseek api, deepseek chat online, deepseek api demo, free deepseek api",
    jsonld=tech_article(
        "DeepSeek playground",
        "Try the DeepSeek API in a browser with no API key, and see the equivalent command-line invocation for every request.",
        "playground/",
    ),
    body=PLAYGROUND_BODY.replace(
        "{{turnstile_widget}}",
        (
            '  <div id="pg-turnstile" class="pg-turnstile"'
            f' data-sitekey="{TURNSTILE_SITEKEY}"></div>\n'
        )
        if TURNSTILE_SITEKEY
        else "",
    ),
    scripts=(
        (
            '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js'
            '?render=explicit&amp;onload=dsTurnstileOnload" async defer></script>\n'
            if TURNSTILE_SITEKEY
            else ""
        )
        + '<script src="{{root}}md.js"></script>\n'
        + '<script src="{{root}}playground.js"></script>\n'
    ),
))

# The peak-window claims tripwire.
#
# The rate card has a --check that compares committed HTML against the
# generator, and `make price-check` compares the CLI's card against the
# gateway's. Neither can see the sentence a reader actually reads: on
# 2026-08-22 weekends came off the peak calendar, PRICE_SCHEDULE learned
# it that day, and three FAQ answers plus the cost page went on telling
# search engines that peak runs "01:00-04:00 and 06:00-10:00 UTC daily".
# Nothing was red. The table and the prose disagreed and only the table
# was checked.
#
# So: every section that quotes the peak windows has to say which days
# they apply on, and the phrase it has to carry is read off PRICE_SCHEDULE
# rather than typed here. Copy that stops matching the data fails the
# build instead of shipping.
#
# The escape hatch is a marker, not a turn of phrase. A news entry about
# a superseded announcement is quoting what was said on a date, and is
# supposed to keep saying it -- but "this sentence is history" is a claim
# the author has to make on purpose, so it is spelled out in the source
# and cannot be satisfied by accident.
HISTORICAL_CLAIM = "<!-- claim:historical -->"


def peak_days_phrase():
    """How the current era restricts peak, as the copy must spell it."""
    latest = sorted({r["effective"] for r in PRICE_SCHEDULE})[-1]
    days = {
        tuple(r["days"]) if r.get("days") else None
        for r in PRICE_SCHEDULE
        if r["effective"] == latest and r["start"] is not None
    }
    if days == {tuple(WEEKDAYS)}:
        return ("Monday to Friday", ("monday to friday", "mon&ndash;fri",
                                     "mon-fri", "weekday"))
    if days == {None}:
        return ("every day", ("every day", "daily"))
    raise SystemExit(
        f"claims: PRICE_SCHEDULE's newest era mixes day restrictions {days}; "
        "the tripwire cannot say what the copy should claim")


def peak_excepts_holidays():
    """Whether the current era's peak rows leave out public holidays."""
    latest = sorted({r["effective"] for r in PRICE_SCHEDULE})[-1]
    return any(r.get("holidays") for r in PRICE_SCHEDULE if r["effective"] == latest)


def check_peak_claims(pages):
    """Fail the build if a rendered claim outlives the schedule.

    `pages` is (name, html). Sections are split on <h2>, because that is
    the unit a reader arrives at from a table of contents or a search
    result -- a caption that names the windows and a heading that dates
    them belong to the same claim.
    """
    want, accepted = peak_days_phrase()
    needs_holidays = peak_excepts_holidays()
    if needs_holidays:
        want += ", except Chinese public holidays"
    spans = [
        f"{_fmt_minutes(r['start'])}&ndash;{_fmt_minutes(r['end'])}"
        for r in PRICE_SCHEDULE if r["start"] is not None
    ]
    if len(spans) < 2:
        return True
    # The JSON-LD answers are plain text, so they spell the dash out.
    forms = [spans, [sp.replace("&ndash;", "-") for sp in spans]]
    bad = []
    for name, html in pages:
        for section in re.split(r"(?=<h2\b)", html):
            flat = re.sub(r"\s+", " ", section)
            if not any(all(sp in flat for sp in f) for f in forms):
                continue
            if HISTORICAL_CLAIM in flat:
                continue
            low = flat.lower()
            if any(a in low for a in accepted) and (
                    not needs_holidays or "public holiday" in low):
                continue
            head = re.search(r"<h2[^>]*>(.*?)</h2>", section, re.S)
            where = re.sub(r"<[^>]+>", "", head.group(1)) if head else "(top of page)"
            bad.append(f"  {name}: {where.strip()[:80]}")
    if bad:
        print(f'claims: a peak-hours claim does not say "{want}", which is '
              "what PRICE_SCHEDULE is in. Say it, or mark the section "
              f'{HISTORICAL_CLAIM}:', file=sys.stderr)
        print("\n".join(bad), file=sys.stderr)
        return False
    return True


# The model names are the second claim that outlives its data. On
# 2026-09-10 DeepSeek retired V4 Flash for V4.1 Flash under a new name,
# and removed the Responses API's server-side web_search in the same drop.
# The CLI learned both in code; a page that still says "deepseek-v4-flash"
# as if it were the model to call, or offers --web-search, would go on
# teaching readers the old API with every check green.
#
# The names are read from the CLI's own source rather than typed here, so
# a rename in client.go moves the tripwire with it.
def model_names():
    """(current flash name, [retired flash names]) from internal/deepseek."""
    src = (ROOT.parent / "internal" / "deepseek" / "client.go").read_text()
    consts = dict(re.findall(r'^\s*(Model\w+)\s*=\s*"([^"]+)"', src, re.M))
    try:
        return consts["ModelFlash"], [consts["ModelFlashVision"], consts["ModelFlashV4"]]
    except KeyError as missing:
        raise SystemExit(f"claims: internal/deepseek/client.go no longer defines {missing}")


# "web search", "web_search", "--web-search", in any case: one spelling
# per line of copy is enough to be a claim about the feature.
WEB_SEARCH = re.compile(r"web[ _-]search", re.I)


def check_model_claims(pages):
    """Fail the build on a retired flash name or a live web-search claim.

    `pages` is (name, text). A section (split on <h2>, or on a markdown
    "## " heading for llms.txt) that names a retired flash model must also
    name the current one, so the old name is only ever read as an alias.
    A section that mentions web search must say it was removed, and no
    code example may offer --web-search. Every rule is waived by the
    historical marker, placed on purpose.
    """
    current, retired = model_names()
    tok = lambda name: re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])")
    cur_re = tok(current)
    old_res = [(n, tok(n)) for n in retired]
    bad = []
    for name, text in pages:
        for section in re.split(r"(?=<h2\b)|(?=^## )", text, flags=re.M):
            flat = re.sub(r"\s+", " ", section)
            if HISTORICAL_CLAIM in flat:
                continue
            head = (re.search(r"<h2[^>]*>(.*?)</h2>", section, re.S)
                    or re.search(r"^## (.*)$", section, re.M))
            where = re.sub(r"<[^>]+>", "", head.group(1)) if head else "(top of page)"
            where = f"  {name}: {where.strip()[:80]}"
            for old, rx in old_res:
                if rx.search(flat) and not cur_re.search(flat):
                    bad.append(f"{where} -- names {old} but never {current}")
                    break
            if WEB_SEARCH.search(flat) and "removed" not in flat.lower():
                bad.append(f"{where} -- mentions web search without saying it was removed")
            # Prose may name the flag to say it fails; an example may not
            # offer it, however the surrounding text is worded.
            elif any("--web-search" in pre for pre in re.findall(r"<pre\b.*?</pre>", flat)):
                bad.append(f"{where} -- a code example offers --web-search")
    if bad:
        print(f"claims: {current} is the flash model and server-side web search "
              "was removed on 2026-09-10. Fix the copy, or mark the section "
              f"{HISTORICAL_CLAIM}:", file=sys.stderr)
        print("\n".join(bad), file=sys.stderr)
        return False
    return True


def build(check_only=False):
    written, stale, rendered = [], [], []
    for page in PAGES:
        out = ROOT / page["slug"] / "index.html" if page["slug"] else ROOT / "index.html"
        html_text = render(page)
        rendered.append((page["slug"] or "/", html_text))
        if check_only:
            if not out.exists() or out.read_text() != html_text:
                stale.append(str(out.relative_to(ROOT)))
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html_text)
        written.append(str(out.relative_to(ROOT)))

    # sitemap: every page, in reading order.
    urls = "\n".join(
        f"  <url><loc>{SITE}/{p['slug']}</loc>"
        f"<changefreq>weekly</changefreq>"
        f"<priority>{'1.0' if not p['slug'] else '0.8'}</priority></url>"
        for p in PAGES
    )
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}\n</urlset>\n"
    )
    robots = (
        "User-agent: *\n"
        "Allow: /\n\n"
        f"Sitemap: {SITE}/sitemap.xml\n"
    )

    for name, text in (("sitemap.xml", sitemap), ("robots.txt", robots)):
        out = ROOT / name
        if check_only:
            if not out.exists() or out.read_text() != text:
                stale.append(name)
        else:
            out.write_text(text)
            written.append(name)

    # 404: served from any depth, so every path in it is absolute.
    notfound = render(dict(
        slug="", crumb="",
        title="Not found: deepseek-cli",
        description="That page does not exist. The deepseek-cli documentation index.",
        keywords="deepseek cli",
        jsonld=SOFTWARE_JSONLD,
        band_sea=True,
        body="""
<h1>404</h1>
<p class="lede">No such page &ndash; deep water. The whole site is eight of them:</p>

<ul>
<li><a href="BASE/">overview</a> &ndash; what it is and why</li>
<li><a href="BASE/install/">install</a> &ndash; binaries, Go, the <code>ds</code> alias, configuration</li>
<li><a href="BASE/commands/">commands</a> &ndash; every command and flag</li>
<li><a href="BASE/formats/">formats</a> &ndash; DeepSeek's four wire formats compared</li>
<li><a href="BASE/cost/">cost</a> &ndash; pricing, the context cache, the usage ledger</li>
<li><a href="BASE/pricing/">pricing</a> &ndash; the dated peak/off-peak schedule and the period right now</li>
<li><a href="BASE/news/">news</a> &ndash; what is changing upstream, including the dated repricing</li>
<li><a href="BASE/agents/">agents</a> &ndash; the scripting contract</li>
<li><a href="BASE/playground/">playground</a> &ndash; the API in a browser, no key needed</li>
</ul>
<p><a href="BASE/">&larr; back to the overview</a></p>
""",
    ))
    # Rewrite the relative links a depth-0 page would emit into absolute
    # ones, since a 404 can be served from any URL.
    notfound = notfound.replace('href="./', f'href="{SITE}/').replace('href="BASE/', f'href="{SITE}/')
    # A 404 is not a page: drop the canonical it inherited from the
    # homepage template, and keep it out of the index.
    notfound = notfound.replace(
        f'<link rel="canonical" href="{SITE}/">',
        '<meta name="robots" content="noindex, follow">')
    notfound = notfound.replace('href="style.css"', f'href="{SITE}/style.css"')
    notfound = notfound.replace('href="favicon.svg"', f'href="{SITE}/favicon.svg"')
    notfound = notfound.replace('src="./waves.js"', f'src="{SITE}/waves.js"')
    out404 = ROOT / "404.html"
    if check_only:
        if not out404.exists() or out404.read_text() != notfound:
            stale.append("404.html")
    else:
        out404.write_text(notfound)
        written.append("404.html")

    # Claims are checked on what was rendered, not on what is on disk, so
    # a stale claim fails the build that would have written it as well as
    # the --check that would have passed it.
    rendered.append(("404.html", notfound))
    if not check_peak_claims(rendered):
        return 1
    llms = ROOT / "llms.txt"
    if not check_model_claims(rendered + [("llms.txt", llms.read_text())]):
        return 1

    if check_only:
        if stale:
            print("stale (run `python3 site/build.py`):", ", ".join(stale), file=sys.stderr)
            return 1
        print(f"site up to date ({len(PAGES)} pages)")
        return 0

    print(f"wrote {len(written)} files: {', '.join(written)}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="fail if the committed HTML is stale")
    sys.exit(build(check_only=ap.parse_args().check))
