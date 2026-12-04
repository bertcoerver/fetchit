# fetchit — Home Assistant add-on

Downloads the feeds in `fetchit.json` into `/media/fetchit` on a schedule, laid
out for Jellyfin, and for the other two add-ons that read it:

| Add-on | Reads `/media/fetchit` to… |
|---|---|
| [rssignal](https://github.com/bertcoerver/rssignal) | send what is new to Signal groups |
| [db-podcast](https://github.com/bertcoerver/db-podcast) | publish chosen feeds as podcasts through Dropbox |
| Jellyfin (e.g. from `alexbelgium/hassio-addons`) | show the videos as series and the audio as albums |

fetchit is the only one that downloads anything. The others never touch the
network for content, and never write to the library, so each runs on its own
schedule without coordinating.

## What you need

- Home Assistant OS on aarch64 (Raspberry Pi 4 or 5) or amd64.
- **A USB SSD rather than an SD card.** Everything is written to disk in full,
  and kept for `keep_days`.
- The **File Editor** or **Samba share** add-on, to put `fetchit.json` on the host.

## Installing

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, and add
   `https://github.com/bertcoerver/fetchit`.
2. Install **fetchit**. Nothing is built on the host: GitHub Actions publishes the
   image for each architecture, and installing is a download.

## Setting up

1. Write your `fetchit.json` in the panel's **Configuration** editor (see below),
   or put it in the add-on's config folder, which the host shows as
   `/addon_configs/<hash>_fetchit/fetchit.json`. Start from `fetchit.example.json`
   in the repository; the README describes every key.
2. Set `on_start` to `dry-run` and start the add-on. The log shows what each feed
   would download, at what quality, and to where. Set it back to `wait`.
3. Start it. The next scheduled run downloads for real.

You can edit `fetchit.json` at any time, in the panel or elsewhere; the next run reads it.

If YouTube starts refusing with "confirm you're not a bot", put a `cookies.txt`
export from a (throwaway) logged-in account next to `fetchit.json` as
`youtube-cookies.txt`. The add-on uses it when it is there.

## The panel

The add-on is **fetchit** in Home Assistant's sidebar — switch on **Show in
sidebar** on its Info page — or **Open Web UI**. It shows the library and the
free disk, when the next run is, and every feed with what the library holds of
it (items, size, newest), when it last downloaded, and its settings. Buttons run
everything, or one feed, for real or as a dry run, and prune now; what a run
prints is shown as it goes.

**Episodes** lists what one feed has in the library, newest first, marking any
that came without a picture (**only without a picture** shows just those).
**Fetch again** deletes an episode and runs its feed, which downloads it anew —
as long as its source still lists it; one that has gone from its source is gone
for good. Each feed's **Episodes** button opens its list. Below that: recent
downloads and the log.

**Link lists** has a tab for every feed whose links are kept in a file of their
own (a `urls_file`, such as Bayam or Les Mini Mondes magazines: the link printed in
each issue). A
tab shows the feed's links; paste a new one (or several) and **Add and
download** fetches it straight away. Only links fetchit can read as a feed are taken —
Bayam and Les Mini Mondes magazine links, ARTE collections, NPO Start series and YouTube channels,
or the link of one video of YouTube, ARTE or NPO Start;
anything else is refused, with the offending links named. Links are added to that feed's file, not to
`fetchit.json`. The **New list** tab makes a new feed, kept for good, with its
links in `lists/<name>.txt` beside `fetchit.json` — the config gains the feed,
with the same check and `.bak` as below.

The first tab is always **Saved for later**: paste the link of one video — a
YouTube video, an ARTE programme, an NPO Start episode — and it is downloaded
into a feed of that name, made with the first link and kept for good. A saved
video is dated the moment it was saved rather than the day it went up, so the
feed reads in the order things were put in it. A YouTube video's link on an
Invidious front end (`https://<instance>/watch?v=…`) is taken as the YouTube
video it shows.

To save from a phone's share sheet instead, three things:

1. Set a **save_token** in the add-on's configuration — any long random text.
2. Under **Network**, give port 8099 a number (8099 will do) and restart the
   add-on. Only saving a link is answered there, and only with the token; the
   panel stays behind Home Assistant.
3. Build the shortcut **Save for later** with `python shortcuts/build.py`
   from [fetchit's repository](https://github.com/bertcoerver/fetchit) (on a
   Mac, which signs it) and add it on the phone. It asks for the address, the
   token and the name of your home Wi-Fi. Give the address as Home Assistant's
   IP address (`http://<IP address>:8099`), not `homeassistant.local`: that
   name also
   leads to IPv6 addresses, which the phone tries first and where the port is
   not published, and the shortcut fails with "the network connection was lost".

Share a video's page to **Save for later** and it is downloaded. Away from
home the link waits on the phone; to have waiting links sent when you come
back, make an automation in the Shortcuts app: **When** Wi-Fi, your network,
*Run Immediately*; **Do** Run Shortcut, *Save for later*.

**e-Primo** appears when a feed is a school's blog on e-Primo
(`https://ent.e-primo.fr/blog/id/…`), which is read as you. Give it your
ÉduConnect identifier and password and **Sign in**: the password is used for
that one sign-in and kept nowhere, and the e-Primo session it gives is kept on
the add-on's own volume. e-Primo ends a session nobody has used for a few hours,
so the add-on uses it every ten minutes, which keeps it going; after the add-on
or the Pi has been off for some hours it wants a new sign-in. The box says
whether e-Primo still accepts the session.
When it no longer does, the blog's feed stops — its run says `Sign in again` —
until you sign in here once more; nothing is skipped in between.

**Clic & Miam** appears when a feed is a canteen's menu on Clic & Miam
(`https://www.clicetmiam.fr/mesmenus/…`), which is read as you too. Give it the
email and password you use on the site and **Sign in** — or, with no password
to hand, paste the `PHPSESSID` of a session you already have (from a browser's
cookies, or the one an Apple Shortcut sends) into the last field instead. Only
the session is kept, on the add-on's own volume. Clic & Miam keeps a session
that is used for months, and every run uses it. When it ends, the menu's feed
stops with `Sign in again` until you do it here once more.

At the bottom is `fetchit.json` itself, to edit. **Save** (or ⌘S / Ctrl+S)
checks it the way a run reads it and refuses one that a run would refuse, saying
what is wrong; a saved file keeps the previous one beside it as
`fetchit.json.bak`. If the file was changed elsewhere (the File Editor, Samba)
after the panel loaded it, the save is refused rather than overwrite that edit:
**Revert** loads the current file. The panel is behind your Home Assistant login.

## Configuration

| Option | Default | |
|---|---|---|
| `on_start` | `wait` | `wait`, `dry-run` or `run` — what to do at startup, before the schedule. The panel's buttons do the same any time. |
| `schedule` | `01:00`, `06:00`, `14:30` | Local times to run at. |
| `keep_days` | `30` | How long downloads stay, unless a feed says otherwise. `0` keeps everything. The config file's own `keep_days` wins over this. |
| `update_yt_dlp` | `true` | Upgrade yt-dlp once a day, before a run. |
| `notify` | (none) | URLs to tell after a run that downloaded something. See below. |
| `notify_token` | (none) | Sent with them as `Authorization: Bearer <token>`. |
| `log_level` | `info` | |

### Scheduling the three together

fetchit's runs should come a little before the others', so they find what it
downloaded — for example fetchit at 01:00, 06:00 and 14:30, rssignal at 01:30,
06:30 and 15:00, and db-podcast at 02:00, 07:00 and 15:30. Nothing breaks if they
overlap: fetchit moves each item into place with its record last, so a reader sees
either all of an item or none of it, and it picks up the rest next time.

### Telling rssignal straight away

Rather than wait for its next scheduled run, rssignal can send what fetchit
downloaded the moment a run ends. After any run that downloaded something,
fetchit POSTs the names of the feeds that got something new to each URL in
`notify`:

```json
{"source": "fetchit", "fetched": 2, "feeds": ["Bureau Buitenland", "3Blue1Brown"]}
```

rssignal runs if one of those feeds is one it sends from, and ignores the rest.
To set it up:

1. In rssignal's options, set an `api_token` (any long random string).
2. Here, add `http://<rssignal's hostname>:8099/api/fetched` to `notify` — the
   hostname is on rssignal's **Info** page, something like `a67c9053-rssignal`
   — and put the same token in `notify_token`.
3. Restart fetchit.

The log says `notified …` after each run that told rssignal, or why it could
not. A missed notification costs nothing: rssignal's own schedule still finds
the new items.

## Jellyfin

Give Jellyfin's add-on access to `/media`, then add two libraries: **Shows** at
`/media/fetchit/shows` and **Music** at `/media/fetchit/podcasts`. For Shows, in
**Manage library**: keep **Nfo** enabled as a metadata reader, untick every metadata
downloader (these series are in no database, and the nearest match is someone
else's), and untick **Nfo** under Metadata savers, so Jellyfin does not write its
own `.nfo` over fetchit's. Infuse can then connect to Jellyfin and shows the same
series, seasons and synopses.

## What lives where

| Path (in the container) | On the host | |
|---|---|---|
| `/config/fetchit.json` | `/addon_configs/<hash>_fetchit/` | the feeds — yours |
| `/media/fetchit/` | `/media/fetchit/` | the library |
| `/media/fetchit/.fetchit/state.json` | | what each feed is done with |
| `/data/cache.json`, `/data/fetchit.log` | add-on volume | speed cache; the log of every run |
| `/data/eprimo-session.json` | add-on volume | the e-Primo session, if you signed in; never the password |
| `/data/clicetmiam-session.json` | add-on volume | the Clic & Miam session, if you signed in; never the password |

`state.json` is what stops a feed starting over: keep it with the library. The cache
can be deleted at the cost of one slow run.
