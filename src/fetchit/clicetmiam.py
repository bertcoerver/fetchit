"""Read a school canteen's menu on Clic & Miam as a feed of one item a day, or a week.

Clic & Miam (``www.clicetmiam.fr``) is where many French school canteens put
their menus. A menu has an address of its own, the canteen and the menu (its
"Primaire", "Adulte", …) as two numbers, and the day after them::

    https://www.clicetmiam.fr/mesmenus/1234/5678/2026/11/30

The feed's ``url`` is that address, with or without the day. The site shows a
past day as "no longer available", so only today and the days after it can be
read at all.

**A day** (the default). Each run reads *today's* page, and only today's: a
day ahead would land in the library, and in a Signal group, days before anyone
can eat it. Today's menu is one text item, laid out to be read as it is: the
day as its title ("Menu du lundi 30 novembre"), and a line per dish with the
course as an emoji ("🍗 Rôti de dinde au jus") as its description. A day
without one — a weekend, a holiday, a Wednesday — is no item at all.

**A week** (``"menu": "week"``). The first run of a week reads every day from
today to Sunday and makes one item of them: "Menus de la semaine du 30
novembre", with each day's menu as a block of its **body** — so a reader that
splits what is too long for one message splits it between days. A day the
canteen has not published yet when it is read is not in it.

Either is listed from :data:`LISTED_FROM` (local time) on, so a run in the
middle of the night does not send it on to anybody while they sleep: the first
scheduled run after it does. It is dated then too. An item has no ``link``:
the page is behind a sign-in, and a link to a sign-in page is no use in a
message. The page's address is the ``menu_link`` field, for whoever wants it.

**Signing in.** The menus are for the canteen's families: asked without a
session, the site sends its sign-in page. It is an ordinary form, an email and
a password, which :func:`sign_in` fills in to get a session — the ``PHPSESSID``
cookie — and keeps *only* that, in a file of its own (see :data:`SESSION_ENV`).
A session copied from a browser, or from an Apple Shortcut that already has
one, can be kept instead (:func:`keep_session`), which needs no password at
all. Clic & Miam keeps a session that is used for months.

A session that has ended stops the feed with :class:`SignedOut`, which says to
sign in again — with ``fetchit clicetmiam-login`` or from the page ``fetchit
serve`` shows. With :data:`USER_ENV` and :data:`PASSWORD_ENV` set, an ended
session is replaced without a word.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from . import cache, feeds
from .download import fetch_text
from .feeds import FeedConfig, FeedError, FeedItem, ParsedFeed

SITE_URL = "https://www.clicetmiam.fr"
HOSTS = ("www.clicetmiam.fr", "clicetmiam.fr")
SIGN_IN_PAGE = f"{SITE_URL}/connexion"
# Signed in, this sends you on to your own menu; signed out, to the sign-in page.
CHECK_URL = f"{SITE_URL}/mesmenus"

# The file the session is kept in. Beside the cache when not set.
SESSION_ENV = "FETCHIT_CLICETMIAM_SESSION"
SESSION_FILE = "clicetmiam-session.json"
# For signing in again without being asked. Optional, and both or neither.
USER_ENV = "FETCHIT_CLICETMIAM_USER"
PASSWORD_ENV = "FETCHIT_CLICETMIAM_PASSWORD"
# The cookie that is the session.
COOKIE = "PHPSESSID"

# From when, local time, a day's menu is listed. Late enough that a run in the
# night sends nobody anything, early enough for a run at six to.
LISTED_FROM = time(5, 0)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
TIMEOUT = 30

_MENU_PATH_RE = re.compile(
    r"^/mesmenus/(?P<site>\d+)/(?P<menu>\d+)(?:/\d{4}/\d{1,2}/\d{1,2})?/?$"
)
# What only the sign-in page has: the form that posts an email and password.
_SIGN_IN_FORM_RE = re.compile(r"""<form\b[^>]*\baction=["'][^"']*/login[-_]?(?:my)?check""", re.I)
_CSRF_RE = re.compile(
    r"""<input\b[^>]*\bname=["']_csrf_token["'][^>]*\bvalue=["']([^"']*)["']"""
    r"""|<input\b[^>]*\bvalue=["']([^"']*)["'][^>]*\bname=["']_csrf_token["']""",
    re.I,
)
_SESSION_VALUE_RE = re.compile(r"^[A-Za-z0-9,-]{16,128}$")
_SPACES_RE = re.compile(r"\s+")

_lock = threading.Lock()


class ClicetmiamError(FeedError):
    """Raised when a Clic & Miam menu cannot be read."""


class SignedOut(ClicetmiamError, feeds.SignedOut):
    """Raised when Clic & Miam wants a sign-in fetchit cannot do by itself."""


SIGN_IN_ADVICE = (
    "Sign in again: `fetchit clicetmiam-login`, or the Clic & Miam box on fetchit's page."
)


# --- the link ---------------------------------------------------------------


def menu_ids(url: str | None) -> tuple[str, str] | None:
    """The canteen and the menu ``url`` names, as ``(site, menu)``, or ``None``."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in HOSTS:
        return None
    match = _MENU_PATH_RE.match(parts.path)
    return (match.group("site"), match.group("menu")) if match else None


def is_clicetmiam_link(url: str | None) -> bool:
    """Whether ``url`` is a Clic & Miam menu this module reads."""
    return menu_ids(url) is not None


def menu_url(site: str, menu: str, day: date) -> str:
    """The page of one day's menu."""
    return f"{SITE_URL}/mesmenus/{site}/{menu}/{day:%Y/%m/%d}"


# --- the session ------------------------------------------------------------


def session_path() -> str:
    """Where the session is kept: :data:`SESSION_ENV`, or beside the cache."""
    override = os.environ.get(SESSION_ENV, "").strip()
    if override:
        return os.path.expanduser(override)
    return os.path.join(os.path.dirname(cache.path()), SESSION_FILE)


def _load_session() -> dict | None:
    try:
        with open(session_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("cookie"), str) or not data["cookie"]:
        return None
    return data


def _save_session(cookie: str, how: str) -> dict:
    """Write the session where only this user can read it."""
    data = {
        "cookie": cookie,
        "signed_in": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "how": how,
    }
    path = session_path()
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".clicetmiam-")  # mkstemp: mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return data


def sign_out() -> None:
    """Forget the session."""
    try:
        os.unlink(session_path())
    except OSError:
        pass


def signed_in_since() -> str | None:
    """When the kept session was made or put here (ISO 8601), or ``None`` without one.

    Says nothing of whether Clic & Miam still honours it; :func:`check` asks.
    """
    session = _load_session()
    return str(session.get("signed_in") or "") or None if session else None


def has_stored_login() -> bool:
    """Whether the environment holds a login to sign in again with."""
    return bool(_stored_login())


def _stored_login() -> tuple[str, str] | None:
    user = os.environ.get(USER_ENV, "").strip()
    password = os.environ.get(PASSWORD_ENV, "")
    return (user, password) if user and password else None


def _headers(cookie: str) -> dict[str, str]:
    return {"Cookie": f"{COOKIE}={cookie}", "User-Agent": USER_AGENT}


def is_sign_in_page(html: str) -> bool:
    """Whether ``html`` is the sign-in page — what Clic & Miam answers without a session."""
    return bool(_SIGN_IN_FORM_RE.search(html or ""))


# --- signing in -------------------------------------------------------------


def _opener(jar: http.cookiejar.CookieJar):
    """What makes the sign-in's requests. Its own function so a test can stand in."""
    return build_opener(HTTPCookieProcessor(jar))


def _page(opener, url: str, data: dict | None = None) -> str:
    body = urlencode(data).encode() if data is not None else None
    request = Request(url, data=body, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            return response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        raise ClicetmiamError(f"The sign-in stopped: Clic & Miam answered {exc.code}.") from exc
    except (URLError, OSError) as exc:
        raise ClicetmiamError(f"The sign-in stopped: Clic & Miam did not answer ({exc}).") from exc


def sign_in(email: str, password: str) -> str:
    """Sign in to Clic & Miam and keep the session. Returns when (ISO 8601).

    Neither the email nor the password is kept, and neither appears in what
    this raises: :class:`ClicetmiamError`.
    """
    email = (email or "").strip()
    if not email or not password:
        raise ClicetmiamError("An email and a password are both needed to sign in.")

    jar = http.cookiejar.CookieJar()
    opener = _opener(jar)
    html = _page(opener, SIGN_IN_PAGE)
    token = _CSRF_RE.search(html)
    if not is_sign_in_page(html) or token is None:
        raise ClicetmiamError(
            "The sign-in page is not the one fetchit knows; Clic & Miam may have changed how signing in goes."
        )
    html = _page(opener, urljoin(SITE_URL, "/login-mycheck"), {
        "_csrf_token": unescape(token.group(1) or token.group(2) or ""),
        "_username": email,
        "_password": password,
        "_submit": "Connexion",
    })
    if is_sign_in_page(html):
        raise ClicetmiamError("Clic & Miam did not accept the email and password.")
    cookie = next(
        (c.value for c in jar if c.name == COOKIE and c.value and c.domain.lstrip(".") in HOSTS),
        None,
    )
    if not cookie:
        raise ClicetmiamError("Clic & Miam accepted the sign-in, but gave no session for it.")
    with _lock:
        return _save_session(cookie, "signed in")["signed_in"]


def keep_session(value: str) -> str:
    """Keep a session copied from elsewhere — a browser, a shortcut. Returns when (ISO 8601).

    ``value`` is the ``PHPSESSID`` cookie's value, or ``PHPSESSID=…`` as a
    Cookie header has it. It is tried first, and kept only if Clic & Miam
    honours it.
    """
    cookie = (value or "").strip().strip(";").strip()
    if cookie.upper().startswith(COOKIE + "="):
        cookie = cookie[len(COOKIE) + 1:].strip()
    if not _SESSION_VALUE_RE.match(cookie):
        raise ClicetmiamError(f"That is not a {COOKIE} value: letters, digits, commas and dashes, and no spaces.")
    if not _honoured(cookie):
        raise ClicetmiamError("Clic & Miam does not accept that session: it has ended, or it was copied wrong.")
    with _lock:
        return _save_session(cookie, "copied")["signed_in"]


def _sign_in_again() -> bool:
    """Replace an ended session from the stored login, if there is one."""
    login = _stored_login()
    if login is None:
        return False
    sign_in(*login)
    return True


# --- asking Clic & Miam -----------------------------------------------------


def _ask(url: str) -> str:
    """The page at ``url``, as the kept session."""
    session = _load_session()
    if session is None:
        raise SignedOut(f"Not signed in to Clic & Miam. {SIGN_IN_ADVICE}")
    html = fetch_text(url, timeout=TIMEOUT, headers=_headers(session["cookie"]))
    if is_sign_in_page(html):
        raise SignedOut(f"Clic & Miam has ended the session. {SIGN_IN_ADVICE}")
    return html


def _get(url: str) -> str:
    """:func:`_ask`, signing in again first where a stored login allows it."""
    try:
        return _ask(url)
    except SignedOut:
        if not _sign_in_again():
            raise
    return _ask(url)


def _honoured(cookie: str) -> bool:
    return not is_sign_in_page(fetch_text(CHECK_URL, timeout=TIMEOUT, headers=_headers(cookie)))


def check() -> bool:
    """Whether Clic & Miam honours the kept session right now. Asks it."""
    session = _load_session()
    if session is None:
        return False
    try:
        return _honoured(session["cookie"])
    except FeedError:
        return False


# --- a day's page -----------------------------------------------------------


_WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre")


def french_date(day: date, *, weekday: bool = True) -> str:
    """``lundi 30 novembre``, ``mardi 1er décembre`` — or without the weekday."""
    number = "1er" if day.day == 1 else str(day.day)
    text = f"{number} {_MONTHS[day.month - 1]}"
    return f"{_WEEKDAYS[day.weekday()]} {text}" if weekday else text


def _plain(text: str) -> str:
    """Lower case, without accents: what the words below are matched against."""
    decomposed = unicodedata.normalize("NFKD", text.lower().replace("œ", "oe"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


# Each course's emoji, by words in its name; the first that matches wins.
_COURSES = (
    (("hors d", "entree"), "🥗"),
    (("garniture", "accompagnement", "legume"), "🥦"),
    (("laitier", "laitage", "fromage", "yaourt"), "🧀"),
    (("dessert", "fruit"), "🍮"),
    (("gouter",), "🥐"),
    (("pain",), "🥖"),
    (("plat", "viande", "poisson", "protid"), "🍗"),
)
_MAIN = "🍗"
# A main course that is fish, or has no meat in it, says so.
_FISH_RE = re.compile(
    r"\b(poissons?|colin|cabillaud|saumon|merlu|merlan|lieu|thon|hoki|sardines?|truite|"
    r"limande|maquereau|calamars?|crevettes?|moules|surimi|poisson pane)\b"
)
_VEGGIE_RE = re.compile(
    r"\b(vegetariens?|vegetariennes?|veggie|vege|omelettes?|oeufs?|falafels?|lentilles|"
    r"pois chiches|tofu|soja|sin carne|vegetales?|quiche aux legumes)\b"
)
_OTHER = "•"


def course_emoji(course: str, dish: str = "") -> str:
    """The emoji a dish of ``course`` is shown with — ``•`` for a course this does not know."""
    name = _plain(course)
    emoji = next((e for words, e in _COURSES if any(w in name for w in words)), _OTHER)
    if emoji == _MAIN:
        if _FISH_RE.search(_plain(dish)):
            return "🐟"
        if _VEGGIE_RE.search(_plain(dish)):
            return "🥚"
    return emoji


@dataclass
class Menu:
    """What one day's page says.

    ``courses`` is each course and its dishes, in the page's order: ``[("Plat",
    ["Rôti de dinde au jus"]), …]``. ``closed`` is the page's own words for a
    day without a menu, which is then empty.
    """

    title: str = ""
    canteen: str = ""
    courses: list[tuple[str, list[str]]] = field(default_factory=list)
    closed: str = ""

    @property
    def dishes(self) -> list[str]:
        return [dish for _, dishes in self.courses for dish in dishes]

    def text(self) -> str:
        """A line per dish, its course as an emoji: ``🍗 Rôti de dinde au jus``."""
        return "\n".join(
            f"{course_emoji(course, dish)} {dish}" for course, dishes in self.courses for dish in dishes
        )

    def course_lines(self) -> str:
        """A line per course, by name: ``Plat : Rôti de dinde au jus``."""
        return "\n".join(
            f"{course} : {' / '.join(dishes)}" if course else " / ".join(dishes)
            for course, dishes in self.courses
        )


def _clean(text: str) -> str:
    return _SPACES_RE.sub(" ", unescape(text)).strip()


def _is_dish(text: str) -> bool:
    """Whether ``text`` names a dish, rather than filling a course that has none.

    A canteen fills the courses a day goes without: ``-`` for no cheese,
    ``(Plat Complet)`` where the main course is the whole meal.
    """
    return any(c.isalpha() for c in text) and not (text.startswith("(") and text.endswith(")"))


class _Page(HTMLParser):
    """Reads :class:`Menu` out of a day's page. See :func:`parse_menu`."""

    # Where each piece of text goes, by the class or id of the tag it is in.
    _WANTED = {
        "menu_composante_title": "course",
        "menu-composante-libelle": "dish",
        "menu-error": "closed",
        "menu_date": "title",
        "print-label": "canteen",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.menu = Menu()
        self._open: list[tuple[str, str | None]] = []  # (tag, what its text is)
        self._text: dict[str, list[str]] = {}

    def _what(self, attrs) -> str | None:
        attributes = {name: value or "" for name, value in attrs}
        for name in (*attributes.get("class", "").split(), attributes.get("id", "")):
            if name in self._WANTED:
                return self._WANTED[name]
        return None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("br", "img", "input", "meta", "link", "hr"):
            return
        what = self._what(attrs)
        if what is not None:
            self._text[what] = []
        self._open.append((tag, what))

    def handle_endtag(self, tag: str) -> None:
        # Close up to the matching tag: a page's HTML is not always tidy.
        for at in range(len(self._open) - 1, -1, -1):
            if self._open[at][0] == tag:
                for _, what in reversed(self._open[at:]):
                    if what is not None:
                        self._done(what, _clean("".join(self._text.pop(what, []))))
                del self._open[at:]
                return

    def handle_data(self, data: str) -> None:
        for _, what in self._open:
            if what is not None and what in self._text:
                self._text[what].append(data)

    def _done(self, what: str, text: str) -> None:
        menu = self.menu
        if what == "course":
            menu.courses.append((text.strip("- ").strip(), []))
        elif what == "dish" and _is_dish(text):
            if not menu.courses:
                menu.courses.append(("", []))
            menu.courses[-1][1].append(text)
        elif what == "closed":
            menu.closed = text
        elif what == "title" and not menu.title:
            menu.title = text
        elif what == "canteen" and not menu.canteen:
            menu.canteen = text


def parse_menu(html: str) -> Menu:
    """What a day's page says: its date, its canteen, and its courses or why there are none.

    Raises :class:`SignedOut` for the sign-in page, and
    :class:`ClicetmiamError` for a page that has neither a menu nor the words
    for a day without one — which is the site having changed, not a day off.
    """
    if is_sign_in_page(html):
        raise SignedOut(f"Clic & Miam has ended the session. {SIGN_IN_ADVICE}")
    parser = _Page()
    parser.feed(html or "")
    parser.close()
    menu = parser.menu
    menu.courses = [(course, dishes) for course, dishes in menu.courses if dishes]
    if not menu.courses and not menu.closed:
        raise ClicetmiamError(
            "The menu's page has neither dishes nor a word on why there are none; "
            "Clic & Miam may have changed its pages."
        )
    return menu


# --- the feed ---------------------------------------------------------------


def _now() -> datetime:
    """Local time now. Its own function so a test can say when it is."""
    return datetime.now().astimezone()


def parse_clicetmiam(cfg: FeedConfig) -> ParsedFeed:
    """Read ``cfg.url``'s menu as a feed of today's item, or this week's — or none.

    See the module's docstring for what ``cfg.menu`` changes. Today's page is
    read even before :data:`LISTED_FROM`, when nothing is listed yet: it keeps
    the session in use, and says what the feed is called.
    """
    ids = menu_ids(cfg.url)
    if ids is None:
        raise ClicetmiamError(f"Not a Clic & Miam menu: {cfg.url!r}")
    site, menu_id = ids
    now = _now()
    today = now.date()
    listed = now.timetz().replace(tzinfo=None) >= LISTED_FROM
    published = datetime.combine(today, LISTED_FROM, tzinfo=now.tzinfo)
    menu = parse_menu(_get(menu_url(site, menu_id, today)))

    if cfg.menu == "week":
        days = [(today, menu)]
        if listed:
            for ahead in range(1, 7 - today.weekday()):
                day = today + timedelta(days=ahead)
                days.append((day, parse_menu(_get(menu_url(site, menu_id, day)))))
        items = [_week_item(cfg, site, menu_id, days, published)] if listed else []
        items = [item for item in items if item is not None]
    else:
        items = [_day_item(cfg, site, menu_id, today, menu, published)] if listed and menu.courses else []

    return ParsedFeed(
        items=items,
        title=menu.canteen or cfg.name,
        description="",
        link=f"{SITE_URL}/mesmenus/{site}/{menu_id}",
        language="fr",
    )


def _day_item(cfg: FeedConfig, site: str, menu_id: str, day: date, menu: Menu, published: datetime) -> FeedItem:
    return FeedItem(
        title=f"Menu du {french_date(day)}",
        description=menu.text(),
        published=published,
        feed_name=cfg.name,
        extra={
            "id": f"clicetmiam:{site}/{menu_id}/{day.isoformat()}",
            "clicetmiam_menu": f"{site}/{menu_id}",
            "menu_link": menu_url(site, menu_id, day),
            "dishes": " - ".join(menu.dishes),
            "courses": menu.course_lines(),
        },
    )


def _week_item(
    cfg: FeedConfig, site: str, menu_id: str, days: list[tuple[date, Menu]], published: datetime
) -> FeedItem | None:
    """One item of every day of ``days`` that has a menu; ``None`` if none has."""
    days = [(day, menu) for day, menu in days if menu.courses]
    if not days:
        return None
    monday = days[0][0] - timedelta(days=days[0][0].weekday())
    year, week, _ = monday.isocalendar()
    body = tuple(
        {"type": "text", "text": f"{french_date(day).capitalize()}\n{menu.text()}"} for day, menu in days
    )
    return FeedItem(
        title=f"Menus de la semaine du {french_date(monday, weekday=False)}",
        description="\n\n".join(block["text"] for block in body),
        published=published,
        feed_name=cfg.name,
        extra={
            "id": f"clicetmiam:{site}/{menu_id}/{year}-W{week:02d}",
            "clicetmiam_menu": f"{site}/{menu_id}",
            "menu_link": menu_url(site, menu_id, days[0][0]),
            "days": str(len(days)),
        },
        body=body,
    )
