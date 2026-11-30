"""Tests for the Clic & Miam canteen menu reader that do not need network access."""

import http.cookiejar
import io
import json
import os
import stat
from datetime import datetime, timedelta, timezone

import pytest

from fetchit import clicetmiam, feeds, media
from fetchit.clicetmiam import (
    ClicetmiamError,
    SignedOut,
    keep_session,
    menu_ids,
    parse_clicetmiam,
    parse_menu,
    sign_in,
)
from fetchit.feeds import FeedConfig, feed_image, item_fields
from fetchit.media import TEXT, item_id, kind_of

MENU_URL = "https://www.clicetmiam.fr/mesmenus/1234/5678"
COOKIE = "testsession0123456789abcd"
CET = timezone(timedelta(hours=1))


def _page(body: str, day: str = "lundi 30 novembre 2026") -> str:
    """A day's page as the site writes it, around ``body``."""
    return f"""<!DOCTYPE html><html><head><title>Clic & Miam - Menu du {day}</title></head><body>
    <ul><li><a href="/logout">Deconnexion</a></li></ul>
    <div id="menu_head_container">
      <h4 id="menu_date" class="violet-title col-xs-12">
            Menu du {day}
      </h4>
      <h3 class="print-label">
            Restaurant Scolaire - EXEMPLE
            - Primaire
      </h3>
      <select id="select_menu_repas"><option value='/mesmenus/1234/5678/2026/11/30' selected='selected'>Primaire</option></select>
    </div>
    <div id="menu_global_container">{body}</div>
    <div id="menu_foot_container"><a href="/mesmenus/1234/5678/2026/12/01">Jour Suivant</a></div>
    </body></html>"""


MENU = _page("""
    <section class="menu_composante_container">
      <h2 class="menu_composante_title">- Hors d&#039;oeuvre -</h2>
      <div class="menu_composante_element">
        <span class="menu-composante-libelle"  >
            Carottes râpées vinaigrette BIO et surimi</span>
        <img src="/images/pictos/produit_bio_BIO.jpg" title="Produit Bio" alt="Produit Bio" id="pictos"/>
      </div>
    </section>
    <section class="menu_composante_container">
      <h2 class="menu_composante_title">- Plat -</h2>
      <div class="menu_composante_element">
        <span class="menu-composante-libelle"  >
            Rôti de dinde au jus</span>
      </div>
      <div class="menu_composante_element">
        <span class="menu-composante-libelle"  style="position:relative;">
            Omelette</span>
      </div>
    </section>
    <section class="menu_composante_container">
      <h2 class="menu_composante_title">- Dessert -</h2>
      <div class="menu_composante_element">
        <span class="menu-composante-libelle"  style="position:relative;">
            Liégeois chocolat</span>
      </div>
    </section>
    <section id="menu_legende"><h6 class='violet-title'>Légende</h6>
      <div class='menu-legende-item'><img src="/images/pictos/produit_bio_BIO.jpg" alt="Produit Bio"/> Produit Bio</div>
    </section>""")

CLOSED = _page("""
    <div class="menu-error">
      <h2>
        Le menu n’est pas encore établi pour cette journée
      </h2>
    </div>""", day="samedi 28 novembre 2026")

SIGN_IN = """<!DOCTYPE html><html><head><title>Clic & Miam - Connexion</title></head><body>
    <form class="form-horizontal" action="/login-mycheck"  method="post">
      <input type="hidden" name="_csrf_token" value="tok&amp;en" />
      <input type="text" class="form-control" id="username" placeholder="Email" name="_username" value="" required="required">
      <input type="password" class="form-control" id="password" placeholder="Mot de passe" name="_password" required="required">
      <input type="submit" class="btn btn-primary" id="_submit" name="_submit" value="Connexion" />
    </form></body></html>"""


@pytest.fixture
def session(tmp_path, monkeypatch):
    """A kept session, in a file of this test's own."""
    path = tmp_path / "clicetmiam-session.json"
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(path))
    path.write_text(json.dumps({"cookie": COOKIE, "signed_in": "2026-11-25T15:16:00+00:00"}))
    return path


def _answers(monkeypatch, answer):
    """Answer every page asked for with ``answer(url, headers)``; returns what was asked."""
    asked = []

    def fake_fetch_text(url, *, timeout=30, headers=None):
        asked.append((url, dict(headers or {})))
        return answer(url, headers or {})

    monkeypatch.setattr(clicetmiam, "fetch_text", fake_fetch_text)
    return asked


def _at(monkeypatch, hour, minute=0):
    monkeypatch.setattr(clicetmiam, "_now", lambda: datetime(2026, 11, 30, hour, minute, tzinfo=CET))


def _cfg(url=MENU_URL):
    return FeedConfig(name="Cantine", url=url)


# --- the link ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url, expected",
    [
        (MENU_URL, ("1234", "5678")),
        (MENU_URL + "/", ("1234", "5678")),
        (MENU_URL + "/2026/11/30", ("1234", "5678")),
        ("https://clicetmiam.fr/mesmenus/1234/5678/2026/1/5", ("1234", "5678")),
        ("http://www.clicetmiam.fr/mesmenus/1234/5678", ("1234", "5678")),
        ("https://www.clicetmiam.fr/mesmenus", None),
        ("https://www.clicetmiam.fr/mesmenus/1234", None),
        ("https://www.clicetmiam.fr/mesmenus/telecharger/day/1234/5678/2026/11/30", None),
        ("https://example.org/mesmenus/1234/5678", None),
        ("", None),
        (None, None),
    ],
)
def test_a_menu_is_known_by_its_canteen_and_menu(url, expected):
    assert menu_ids(url) == expected
    assert clicetmiam.is_clicetmiam_link(url) is (expected is not None)


def test_a_menu_is_not_a_line_for_a_link_list():
    assert media.link_source(MENU_URL) is None


# --- a day's page -----------------------------------------------------------


def test_a_page_becomes_its_courses_in_order():
    menu = parse_menu(MENU)
    assert menu.title == "Menu du lundi 30 novembre 2026"
    assert menu.canteen == "Restaurant Scolaire - EXEMPLE - Primaire"
    assert menu.courses == [
        ("Hors d'oeuvre", ["Carottes râpées vinaigrette BIO et surimi"]),
        ("Plat", ["Rôti de dinde au jus", "Omelette"]),
        ("Dessert", ["Liégeois chocolat"]),
    ]
    assert menu.text() == (
        "🥗 Carottes râpées vinaigrette BIO et surimi\n"
        "🍗 Rôti de dinde au jus\n"
        "🥚 Omelette\n"
        "🍮 Liégeois chocolat"
    )
    assert menu.course_lines() == (
        "Hors d'oeuvre : Carottes râpées vinaigrette BIO et surimi\n"
        "Plat : Rôti de dinde au jus / Omelette\n"
        "Dessert : Liégeois chocolat"
    )
    assert menu.closed == ""


def test_a_course_with_nothing_in_it_is_left_out():
    menu = parse_menu(_page("""
        <section class="menu_composante_container"><h2 class="menu_composante_title">- Plat -</h2>
          <div class="menu_composante_element"><span class="menu-composante-libelle">Tartiflette</span></div></section>
        <section class="menu_composante_container"><h2 class="menu_composante_title">- Garniture -</h2>
          <div class="menu_composante_element"><span class="menu-composante-libelle">(Plat Complet)</span></div></section>
        <section class="menu_composante_container"><h2 class="menu_composante_title">- Produit Laitier -</h2>
          <div class="menu_composante_element"><span class="menu-composante-libelle">-</span></div></section>"""))
    assert menu.courses == [("Plat", ["Tartiflette"])]


@pytest.mark.parametrize(
    "course, dish, emoji",
    [
        ("Hors d'oeuvre", "Macédoine", "🥗"),
        ("Entrée", "Velouté", "🥗"),
        ("Plat", "Sauté de porc", "🍗"),
        ("Plat", "Colin meunière MSC", "🐟"),
        ("Plat", "Chili sin carne à l'egrainé de soja", "🥚"),
        ("Plat", "Omelette aux fines herbes", "🥚"),
        ("Plat", "Milieu de gigot", "🍗"),
        ("Garniture", "Riz pilaf", "🥦"),
        ("Produit Laitier", "Gouda", "🧀"),
        ("Dessert", "Fruit frais", "🍮"),
        ("Goûter", "Pain au chocolat", "🥐"),
        ("Surprise", "Gâteau", "•"),
    ],
)
def test_each_course_has_its_emoji(course, dish, emoji):
    assert clicetmiam.course_emoji(course, dish) == emoji


@pytest.mark.parametrize(
    "day, text",
    [("2026-11-30", "lundi 30 novembre"), ("2026-12-01", "mardi 1er décembre"), ("2027-08-15", "dimanche 15 août")],
)
def test_a_day_is_written_in_french(day, text):
    assert clicetmiam.french_date(datetime.fromisoformat(day).date()) == text


def test_a_day_without_a_menu_says_why():
    menu = parse_menu(CLOSED)
    assert (menu.courses, menu.closed) == ([], "Le menu n’est pas encore établi pour cette journée")


def test_the_sign_in_page_is_a_session_that_ended():
    with pytest.raises(SignedOut, match="clicetmiam-login"):
        parse_menu(SIGN_IN)


def test_a_page_with_neither_a_menu_nor_the_words_for_none_is_the_site_changing():
    with pytest.raises(ClicetmiamError, match="changed its pages"):
        parse_menu(_page("<p>Bienvenue</p>"))


# --- the feed ---------------------------------------------------------------


def test_todays_menu_is_one_text_item(session, monkeypatch):
    _at(monkeypatch, 6, 0)
    asked = _answers(monkeypatch, lambda url, headers: MENU)
    parsed = parse_clicetmiam(_cfg(MENU_URL + "/2026/11/02"))

    assert asked == [(MENU_URL + "/2026/11/30", {
        "Cookie": f"PHPSESSID={COOKIE}", "User-Agent": clicetmiam.USER_AGENT})]
    assert (parsed.title, parsed.link, parsed.language) == (
        "Restaurant Scolaire - EXEMPLE - Primaire", MENU_URL, "fr")
    [item] = parsed.items
    assert item.title == "Menu du lundi 30 novembre"
    assert item.description.startswith("🥗 Carottes")
    # A sign-in page is no use in a message; the address is a field of its own.
    assert item.link is None and item.body == ()
    assert item.published == datetime(2026, 11, 30, 5, 0, tzinfo=CET)
    assert kind_of(item) == TEXT
    assert item_id(item) == "clicetmiam:1234/5678/2026-11-30"
    fields = item_fields(item)
    assert fields["dishes"] == "Carottes râpées vinaigrette BIO et surimi - Rôti de dinde au jus - Omelette - Liégeois chocolat"
    assert fields["published_weekday"] == "Monday"
    assert fields["menu_link"] == MENU_URL + "/2026/11/30"
    assert fields["courses"].startswith("Hors d'oeuvre : Carottes")


def test_a_menu_is_not_listed_in_the_night(session, monkeypatch):
    _at(monkeypatch, 1, 0)
    asked = _answers(monkeypatch, lambda url, headers: MENU)
    parsed = parse_clicetmiam(_cfg())
    # Read all the same: the session is used, and the feed is named.
    assert len(asked) == 1 and parsed.items == [] and parsed.title.startswith("Restaurant Scolaire")


def test_a_day_without_a_menu_is_no_item(session, monkeypatch):
    _at(monkeypatch, 6, 0)
    _answers(monkeypatch, lambda url, headers: CLOSED)
    assert parse_clicetmiam(_cfg()).items == []


def _week(cfg_url=MENU_URL):
    return FeedConfig(name="Cantine", url=cfg_url, menu="week")


def _by_day(pages):
    """Answer each day's page from ``pages``: a date -> the page; a closed one otherwise."""
    return lambda url, headers: pages.get(url.rsplit("/mesmenus/1234/5678/", 1)[1], CLOSED)


def test_a_week_is_one_item_of_every_day_with_a_menu(session, monkeypatch):
    _at(monkeypatch, 6, 0)
    asked = _answers(monkeypatch, _by_day({"2026/11/30": MENU, "2026/12/01": MENU, "2026/12/03": MENU}))
    [item] = parse_clicetmiam(_week()).items

    # Monday to Sunday, today first.
    assert [url.rsplit("5678/", 1)[1] for url, _ in asked] == [
        "2026/11/30", "2026/12/01", "2026/12/02", "2026/12/03", "2026/12/04", "2026/12/05", "2026/12/06"]
    assert item.title == "Menus de la semaine du 30 novembre"
    assert item_id(item) == "clicetmiam:1234/5678/2026-W49"
    assert item.link is None
    assert [block["text"].split("\n", 1)[0] for block in item.body] == [
        "Lundi 30 novembre", "Mardi 1er décembre", "Jeudi 3 décembre"]
    assert item.body[0]["text"].split("\n", 1)[1] == parse_menu(MENU).text()
    assert item.description == "\n\n".join(block["text"] for block in item.body)
    assert item.published == datetime(2026, 11, 30, 5, 0, tzinfo=CET)


def test_a_week_read_late_is_the_rest_of_it_under_the_same_id(session, monkeypatch):
    monkeypatch.setattr(clicetmiam, "_now", lambda: datetime(2026, 12, 3, 14, 30, tzinfo=CET))
    asked = _answers(monkeypatch, _by_day({"2026/12/03": MENU}))
    [item] = parse_clicetmiam(_week()).items
    assert len(asked) == 4  # Thursday to Sunday
    assert (item.title, item_id(item)) == ("Menus de la semaine du 30 novembre", "clicetmiam:1234/5678/2026-W49")


def test_a_week_without_a_menu_or_before_morning_is_no_item(session, monkeypatch):
    _at(monkeypatch, 6, 0)
    _answers(monkeypatch, lambda url, headers: CLOSED)
    assert parse_clicetmiam(_week()).items == []

    _at(monkeypatch, 1, 0)
    asked = _answers(monkeypatch, lambda url, headers: MENU)
    assert parse_clicetmiam(_week()).items == [] and len(asked) == 1


def test_menu_is_a_key_for_a_canteen_only():
    def load(feed):
        return feeds.load_feeds([{"name": "Cantine", **feed}])

    assert load({"url": MENU_URL})[0].menu == "day"
    assert load({"url": MENU_URL, "menu": "week"})[0].menu == "week"
    with pytest.raises(feeds.FeedError, match="must be one of"):
        load({"url": MENU_URL, "menu": "month"})
    with pytest.raises(feeds.FeedError, match="only for a canteen"):
        load({"url": "https://example.org/feed", "menu": "week"})


def test_without_a_session_the_feed_waits_for_a_sign_in(tmp_path, monkeypatch):
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(tmp_path / "none.json"))
    _answers(monkeypatch, lambda url, headers: pytest.fail("asked without a session"))
    with pytest.raises(SignedOut, match="Not signed in") as raised:
        parse_clicetmiam(_cfg())
    # What a run reports as "stopped", without a traceback, whichever site it is.
    assert isinstance(raised.value, feeds.SignedOut)


def test_an_ended_session_is_replaced_from_a_stored_login(session, monkeypatch):
    _at(monkeypatch, 7, 30)
    monkeypatch.setenv(clicetmiam.USER_ENV, "parent@example.org")
    monkeypatch.setenv(clicetmiam.PASSWORD_ENV, "s3cret")
    signed_in = []

    def fake_sign_in(email, password):
        signed_in.append(email)
        clicetmiam._save_session("newsession0123456789", "signed in")

    monkeypatch.setattr(clicetmiam, "sign_in", fake_sign_in)
    _answers(monkeypatch, lambda url, headers: MENU if "newsession" in headers["Cookie"] else SIGN_IN)
    assert len(parse_clicetmiam(_cfg()).items) == 1
    assert signed_in == ["parent@example.org"]


def test_a_menu_has_no_artwork_to_look_for(monkeypatch):
    _answers(monkeypatch, lambda url, headers: pytest.fail("looked for artwork"))
    monkeypatch.setattr(feeds, "_read", lambda *a, **k: pytest.fail("read as a feed"))
    assert feed_image(_cfg()) is None


# --- the session ------------------------------------------------------------


@pytest.mark.parametrize("pasted", [COOKIE, f" PHPSESSID={COOKIE}; "])
def test_a_session_pasted_in_is_tried_then_kept_for_this_user_only(tmp_path, monkeypatch, pasted):
    path = tmp_path / "state" / "clicetmiam-session.json"
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(path))
    asked = _answers(monkeypatch, lambda url, headers: MENU)

    keep_session(pasted)

    assert asked[0][0] == clicetmiam.CHECK_URL
    assert asked[0][1]["Cookie"] == f"PHPSESSID={COOKIE}"
    data = json.loads(path.read_text())
    assert (data["cookie"], data["how"]) == (COOKIE, "copied")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert clicetmiam.signed_in_since() == data["signed_in"]


def test_a_session_that_is_not_accepted_is_not_kept(tmp_path, monkeypatch):
    path = tmp_path / "clicetmiam-session.json"
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(path))
    _answers(monkeypatch, lambda url, headers: SIGN_IN)
    with pytest.raises(ClicetmiamError, match="does not accept"):
        keep_session(COOKIE)
    with pytest.raises(ClicetmiamError, match="not a PHPSESSID"):
        keep_session("two words")
    assert not path.exists()


def test_check_asks_whether_the_session_is_still_good(session, monkeypatch):
    answer = {"page": MENU}
    _answers(monkeypatch, lambda url, headers: answer["page"])
    assert clicetmiam.check() is True
    answer["page"] = SIGN_IN
    assert clicetmiam.check() is False
    clicetmiam.sign_out()
    assert clicetmiam.signed_in_since() is None and clicetmiam.check() is False


# --- signing in -------------------------------------------------------------


def _cookie(name, value, domain="www.clicetmiam.fr"):
    return http.cookiejar.Cookie(
        0, name, value, None, False, domain, False, False, "/", True, False, None, False, None, None, {}
    )


def _fake_site(monkeypatch, *, accepts="s3cret"):
    """Stand in for the site's two pages. Returns the forms posted to it."""
    posted = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Opener:
        def __init__(self, jar):
            self.jar = jar

        def open(self, request, timeout=None):
            if request.data is None:
                assert request.full_url == clicetmiam.SIGN_IN_PAGE
                self.jar.set_cookie(_cookie("PHPSESSID", "anonymous0123456789"))
                return Response(SIGN_IN.encode())
            assert request.full_url == "https://www.clicetmiam.fr/login-mycheck"
            form = dict(pair.split("=", 1) for pair in request.data.decode().split("&"))
            posted.append(form)
            if form["_password"] != accepts:
                return Response(SIGN_IN.encode())
            self.jar.set_cookie(_cookie("PHPSESSID", "signedin0123456789ab"))
            self.jar.set_cookie(_cookie("PHPSESSID", "elsewhere0123456789", domain="example.org"))
            return Response(MENU.encode())

    monkeypatch.setattr(clicetmiam, "_opener", Opener)
    return posted


def test_signing_in_keeps_the_session_and_nothing_else(tmp_path, monkeypatch):
    path = tmp_path / "clicetmiam-session.json"
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(path))
    posted = _fake_site(monkeypatch)

    sign_in(" parent@example.org ", "s3cret")

    [form] = posted
    assert form["_csrf_token"] == "tok%26en"  # the page's token, unescaped, then form-encoded
    assert form["_username"] == "parent%40example.org"
    data = json.loads(path.read_text())
    assert (data["cookie"], data["how"]) == ("signedin0123456789ab", "signed in")
    assert "s3cret" not in path.read_text() and "parent" not in path.read_text()


def test_a_wrong_password_is_said_and_keeps_nothing(tmp_path, monkeypatch):
    path = tmp_path / "clicetmiam-session.json"
    monkeypatch.setenv(clicetmiam.SESSION_ENV, str(path))
    _fake_site(monkeypatch)
    with pytest.raises(ClicetmiamError, match="did not accept") as raised:
        sign_in("parent@example.org", "wrong")
    assert "wrong" not in str(raised.value)
    assert not path.exists()


def test_signing_in_needs_both_answers():
    with pytest.raises(ClicetmiamError, match="both needed"):
        sign_in("parent@example.org", "")
