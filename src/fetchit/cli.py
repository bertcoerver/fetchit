"""Command-line interface.

Subcommands:
    run             read every feed and download what is new into the library
    fields          list the fields a feed's items have, for writing filters
    prune           delete what has outlived its feed's keep_days
    forget          delete episodes and let the next run fetch them again
    doctor          check the tools, the config and the library
    eprimo-login    sign in to e-Primo, for a school blog behind ÉduConnect
    clicetmiam-login  sign in to Clic & Miam, for a school canteen's menu
    serve           run on a schedule, with a web GUI
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

from . import __version__, timing
from .config import ConfigError, config_path, load_config
from .errorlog import log_path
from .feeds import FeedConfig, FeedError, apply_filters, item_fields, parse_feed
from .library import FEED_MAX, prune, safe_name
from .media import TEXT, item_id, kind_of
from .run import AlreadyRunning, Episode, episodes, forget, run


def _cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config, library=args.library)
    if args.timings:
        timing.enable()
    try:
        summary = run(config, dry_run=args.dry_run, only=args.feed)
    except AlreadyRunning as exc:
        # The run that is going will get there; this one being redundant is not
        # a failure, and an unattended scheduler should not read it as one.
        print(f"Nothing to do: {exc}.", file=sys.stderr)
        return 0
    finally:
        if args.timings:
            timing.report()
    verb = "would be fetched" if args.dry_run else "fetched"
    print(f"{summary.fetched} item(s) {verb}.")
    return 0


def _cmd_fields(args: argparse.Namespace) -> int:
    if args.url:
        cfg = FeedConfig(url=args.url, name=args.feed or "feed")
    else:
        config = load_config(args.config, library=args.library)
        if not config.feeds:
            raise ConfigError("The config has no feeds.")
        cfg = config.feeds[0]
        if args.feed:
            wanted = args.feed.casefold()
            matches = [c for c in config.feeds if wanted in (c.name.casefold(), c.url.casefold())]
            if not matches:
                raise ConfigError(f"No feed called {args.feed!r} in the config.")
            cfg = matches[0]

    parsed = parse_feed(cfg)
    items = parsed.items
    if not items:
        print(f"{cfg.name}: the feed has no items (or nothing changed since the last run).")
        return 0
    index = min(max(args.item, 1), len(items)) - 1
    item = items[index]
    kept = "kept by this feed's filters" if apply_filters([item], cfg.filters) else "dropped by this feed's filters"

    print(f"Fields for {cfg.name} (item {index + 1} of {len(items)}, {kept}):\n")
    fields = item_fields(item)
    width = max(len(key) for key in fields)
    core = set(list(fields)[:12])
    for key, value in fields.items():
        shown = value if len(value) <= 70 else value[:67] + "..."
        extra = "" if key in core else "   (extra)"
        print(f"  {key:<{width}}  {shown}{extra}")
    kind = kind_of(item)
    print(f"\n  kind: {kind}{'' if kind != TEXT else ' (nothing to download)'}")
    print(f"  id:   {item_id(item)}")
    return 0


def _cmd_prune(args: argparse.Namespace) -> int:
    config = load_config(args.config, library=args.library)
    removed = prune(
        config.library,
        {safe_name(c.name, limit=FEED_MAX): config.keep_days_for(c) for c in config.feeds},
        default=config.keep_days,
    )
    print(f"{removed} item(s) expired.")
    return 0


def _cmd_forget(args: argparse.Namespace) -> int:
    config = load_config(args.config, library=args.library)
    known = episodes(config, args.feed)
    if not args.episode:
        if not known:
            print(f"{args.feed}: no episodes.")
        for episode in known:
            print(_episode_line(episode))
        return 0

    chosen: list[Episode] = []
    for wanted in args.episode:
        matches = _matching(known, wanted)
        if not matches:
            raise ConfigError(f"No episode of {args.feed!r} is {wanted!r} or has it in its title.")
        if len(matches) > 1:
            listed = "\n".join(_episode_line(e) for e in matches)
            raise ConfigError(f"{wanted!r} matches {len(matches)} episodes; name one by its id:\n{listed}")
        chosen += matches

    try:
        gone = forget(config, args.feed, [e.id for e in chosen])
    except AlreadyRunning as exc:
        print(f"Not now: {exc}.", file=sys.stderr)
        return 1
    for episode in gone:
        print(f"Forgot {episode.title or episode.id}")
    print(f"{len(gone)} episode(s) will be fetched again by the next run of {args.feed}, if its source still lists them.")
    return 0


def _matching(known: list[Episode], wanted: str) -> list[Episode]:
    """The episode whose id is ``wanted``, or failing that, those with it in their title."""
    exact = [e for e in known if e.id == wanted]
    if exact:
        return exact
    text = wanted.casefold()
    return [e for e in known if text in e.title.casefold()]


def _episode_line(episode: Episode) -> str:
    date = (episode.published or "")[:10] or "undated   "
    title = episode.title if episode.in_library else "(not in the library)"
    flag = "" if episode.picture or not episode.in_library else "   [no picture]"
    return f"  {date}  {title}{flag}\n              id: {episode.id}"


def _cmd_doctor(args: argparse.Namespace) -> int:
    ok = True
    print(f"fetchit {__version__}")
    for tool, why in (
        ("ffmpeg", "ARTE videos, and joining YouTube's video and audio"),
        ("ffprobe", "reading a downloaded file's length"),
        ("yt-dlp", "YouTube feeds (`pip install fetchit[video]`)"),
        ("deno", "YouTube's JavaScript challenges when signed in (`pip install fetchit[video]`)"),
    ):
        found = shutil.which(tool)
        print(f"  {tool:<8} {found or 'not found'}  — needed for {why}")
    path = config_path(args.config)
    try:
        config = load_config(args.config, library=args.library)
    except FeedError as exc:
        print(f"  config   {path}: {exc}")
        return 1
    print(f"  config   {path}: {len(config.feeds)} feed(s)")
    print(f"  library  {config.library}")
    try:
        os.makedirs(config.library, exist_ok=True)
        probe = os.path.join(config.library, ".fetchit-write-test")
        with open(probe, "w") as fh:
            fh.write("ok")
        os.unlink(probe)
    except OSError as exc:
        print(f"           not writable: {exc}")
        ok = False
    keep = config.keep_days
    print(f"  keep     {'everything' if keep == 0 else f'{keep} day(s)'} unless a feed says otherwise")
    print(f"  log      {log_path()}")
    return 0 if ok else 1


def _cmd_eprimo_login(args: argparse.Namespace) -> int:
    import getpass

    from . import eprimo
    from .config import load_dotenv_once

    load_dotenv_once()
    if args.status:
        since = eprimo.signed_in_since()
        if since is None:
            print("Not signed in to e-Primo.")
            return 1
        alive = eprimo.check()
        print(f"Signed in to e-Primo on {since}; the session is {'still good' if alive else 'no longer accepted'}.")
        return 0 if alive else 1
    if args.forget:
        eprimo.sign_out()
        print("The e-Primo session is forgotten.")
        return 0

    user = args.user or input("ÉduConnect identifier: ").strip()
    password = getpass.getpass("ÉduConnect password (used once, kept nowhere): ")
    eprimo.sign_in(user, password)
    print(f"Signed in. The session is kept in {eprimo.session_path()}; the password is not kept.")
    return 0


def _cmd_clicetmiam_login(args: argparse.Namespace) -> int:
    import getpass

    from . import clicetmiam
    from .config import load_dotenv_once

    load_dotenv_once()
    if args.status:
        since = clicetmiam.signed_in_since()
        if since is None:
            print("Not signed in to Clic & Miam.")
            return 1
        alive = clicetmiam.check()
        print(f"Signed in to Clic & Miam on {since}; the session is {'still good' if alive else 'no longer accepted'}.")
        return 0 if alive else 1
    if args.forget:
        clicetmiam.sign_out()
        print("The Clic & Miam session is forgotten.")
        return 0
    if args.cookie is not None:
        cookie = args.cookie or getpass.getpass(f"{clicetmiam.COOKIE} (from a browser or a shortcut): ")
        clicetmiam.keep_session(cookie)
        print(f"Clic & Miam accepts that session. It is kept in {clicetmiam.session_path()}.")
        return 0

    user = args.user or input("Clic & Miam email: ").strip()
    password = getpass.getpass("Clic & Miam password (used once, kept nowhere): ")
    clicetmiam.sign_in(user, password)
    print(f"Signed in. The session is kept in {clicetmiam.session_path()}; the password is not kept.")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(args.config, library=args.library, host=args.host, port=args.port, on_start=args.on_start)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fetchit", description="Download feeds into a media library."
    )
    parser.add_argument("--version", action="version", version=f"fetchit {__version__}")
    parser.add_argument("--config", help="config file (default: $FETCHIT_CONFIG or fetchit.json)")
    parser.add_argument("--library", help="library folder (default: $FETCHIT_LIBRARY, the config's, or ~/fetchit)")
    commands = parser.add_subparsers(dest="command", required=True)

    run_ = commands.add_parser("run", help="download what is new")
    run_.add_argument("--dry-run", action="store_true", help="say what would be downloaded, and download nothing")
    run_.add_argument("--feed", action="append", metavar="NAME", help="only this feed (repeatable)")
    run_.add_argument("--timings", action="store_true", help="report where the run's time went")
    run_.set_defaults(handler=_cmd_run)

    fields = commands.add_parser("fields", help="list the fields of a feed's items")
    fields.add_argument("--feed", help="the feed, by name or url (default: the first)")
    fields.add_argument("--url", help="a feed that is not in the config yet")
    fields.add_argument("--item", type=int, default=1, help="which item to sample (default: 1)")
    fields.set_defaults(handler=_cmd_fields)

    prune_ = commands.add_parser("prune", help="delete what has outlived keep_days")
    prune_.set_defaults(handler=_cmd_prune)

    forget_ = commands.add_parser(
        "forget",
        help="delete episodes and let the next run fetch them again",
        description="Delete episodes from the library and from what fetchit remembers, so the "
                    "next run of the feed downloads them again. Without an episode, list the feed's.",
    )
    forget_.add_argument("feed", help="the feed, by name")
    forget_.add_argument("episode", nargs="*",
                         help="an episode's id, or text from its title that only it has")
    forget_.set_defaults(handler=_cmd_forget)

    doctor = commands.add_parser("doctor", help="check the tools, the config and the library")
    doctor.set_defaults(handler=_cmd_doctor)

    login = commands.add_parser(
        "eprimo-login",
        help="sign in to e-Primo, for a school blog behind ÉduConnect",
        description="Sign in to e-Primo through ÉduConnect and keep the session, so runs can read "
                    "a school blog. The password is asked for, used once, and kept nowhere.",
    )
    login.add_argument("--user", help="the ÉduConnect identifier (asked for otherwise)")
    login.add_argument("--status", action="store_true", help="say whether a session is kept and still accepted")
    login.add_argument("--forget", action="store_true", help="forget the kept session")
    login.set_defaults(handler=_cmd_eprimo_login)

    menus = commands.add_parser(
        "clicetmiam-login",
        help="sign in to Clic & Miam, for a school canteen's menu",
        description="Sign in to Clic & Miam and keep the session, so runs can read a canteen's menu. "
                    "The password is asked for, used once, and kept nowhere. Or keep a session "
                    "copied from a browser or a shortcut with --cookie, which needs no password.",
    )
    menus.add_argument("--user", help="the email you sign in with (asked for otherwise)")
    menus.add_argument("--cookie", nargs="?", const="", metavar="PHPSESSID",
                       help="keep this session instead of signing in (asked for if left out)")
    menus.add_argument("--status", action="store_true", help="say whether a session is kept and still accepted")
    menus.add_argument("--forget", action="store_true", help="forget the kept session")
    menus.set_defaults(handler=_cmd_clicetmiam_login)

    serve = commands.add_parser(
        "serve",
        help="run on a schedule, with a web GUI",
        description="Run at the times in FETCHIT_SCHEDULE (e.g. 01:00,06:00,14:30) and serve a GUI.",
    )
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8099, help="port to listen on (default: 8099)")
    serve.add_argument("--on-start", choices=("wait", "dry-run", "run"), default="wait",
                       help="what to do at once, before the schedule takes over (default: wait)")
    serve.set_defaults(handler=_cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.handler(args)
    except FeedError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
