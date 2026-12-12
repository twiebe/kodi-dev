# kodi-dev

Isolated test environment for Kodi add-ons: Kodi 21.2 (Omega, or 22 Piers, see
[Kodi 22](#kodi-22-piers)) and a Jellyfin
server in Docker, seeded with test media and users, driven from the command
line with `./kdev`. Everything runs locally and binds to `127.0.0.1` only.

The goal is that add-on changes can be tested end to end (by a person or by an
agent) without a real Kodi box: start Kodi, browse the add-on, play media,
read the log, take screenshots and check the server state.

## What is inside

| Service    | What it is                                                         | Port (127.0.0.1) |
|------------|--------------------------------------------------------------------|------------------|
| `kodi`     | Debian with Kodi `${KODI_VERSION}` (default 21.2), Xvfb + software GL, PulseAudio null sink | 8080 JSON-RPC, 5900 VNC |
| `jellyfin` | `jellyfin/jellyfin:${JELLYFIN_VERSION}` (default 12.3)              | 8096             |
| `faultproxy` | Proxy in front of Jellyfin that fails selected requests (`kdev fault`) | 8097           |
| `plex`     | Optional: `plexinc/pms-docker:${PLEX_VERSION}` (default 1.43.5), only with `KDEV_PLEX=1`, see [Plex](#plex) | 32400 |

- The add-on under test is bind-mounted into Kodi's add-ons folder, so code
  changes are live. Python service code needs `./kdev restart`.
- Add-on dependencies (`<import addon=...>`) are installed from the official
  Kodi Omega repository on container start, and all user add-ons are enabled.
- Kodi logs at debug level. Its profile lives in `data/kodi/` (log:
  `data/kodi/temp/kodi.log`).
- Kodi itself has no hardware video decoding and no sound output. Playback
  runs in software, audio goes into a null sink in real time.

## Kodi version

Kodi is installed from Debian packages, set in `.env`:

```sh
KODI_DEBIAN_SUITE=trixie    # 21.2 in trixie (Debian 13), 21.3 in forky (testing)
KODI_VERSION=2:21.2*        # apt version glob
```

trixie is the default: its Kodi runs Python 3.13 like CoreELEC; forky's Kodi
runs Python 3.14 (since October 2026), which was less stable.

`./kdev up` rebuilds the image after a change; each suite gets its own image
tag, so switching back and forth does not rebuild every time. Only versions a
Debian suite currently ships are available, and testing moves on: if a build
fails with "version not found", check with
`docker run --rm debian:trixie-slim sh -c 'apt-get update -qq; apt-cache madison kodi'`.

### Kodi 22 (Piers)

`KDEV_KODI=22` (in `.env`, an instance's `.env` or the environment) takes Kodi 22
instead. No current Kodi 22 is packaged anywhere (Debian has 21.3 at most, the
team-xbmc PPAs stopped in 2024), so its image is built from a git tag of
xbmc/xbmc (`kodi/Dockerfile.source`, `KODI_REF`, default `22.0rc2-Piers`) and
tagged `kodi-dev/kodi:<KODI_REF>`, next to the 21 image. The first build takes
a while (Kodi with its own ffmpeg and SWIG, about a quarter of an hour on 14 cores, 3 GB);
pass `KODI_JOBS=N` to the build to use fewer. To follow a new tag, set
`KODI_REF` (or raise the default in `kdev`'s `KODI_BUILDS`) and `./kdev up`.

A pool keeps the Kodi it was made with (`instances/NAME/data/kodi.version`):
Kodi migrates a profile's libraries to its own version on the first start, and an
older Kodi cannot read them back. So Kodi 22 gets a pool of its own:

```sh
KDEV_POOL=k22 KDEV_KODI=22 ./kdev pool up 4 --skin DIR   # then KDEV_POOL=k22 alone
```

It copies the default pool's template (made with 21); each worker's Kodi 22
migrates its copy on the first start. `pool up` with another `KDEV_KODI` than
the pool's stops with a hint, and a worker's `.env` pins its Kodi, so an
exported `KDEV_KODI` does not start it in the other one. Add-on dependencies
still come from the Omega repository, which Kodi 22 accepts.

## Setup

```sh
cp .env.example .env   # set ADDON_DIR and ADDON_ID
./kdev up              # build and start, waits until Kodi and Jellyfin are ready
./kdev seed            # test media, Jellyfin setup, add-on profile
```

The add-on folder must contain an `addon.xml`. Jellyfin for Kodi and JellyCon
generate it: `python3 build.py --version py3` in the checkout (needs pyyaml).
`kdev up` stops when it is missing.

Start over from nothing: `./kdev reset --yes` (deletes `data/`).

### A new machine

The order matters: every pool copies the default pool's template, which is made
from `data/` once, so `data/` has to be complete before the first `pool up`.

1. Checkouts on the branches the tests expect: Jellyfin for Kodi on `release`,
   with its `addon.xml` generated (above); the TMDb Helper fork on `release`
   (the clone's default branch is upstream's, which Nightcity does not run with).
2. `.env` with `ADDON_DIR`/`ADDON_ID` of Jellyfin for Kodi, then `./kdev up` and
   `./kdev seed --extras`. With Jellyfin for Kodi in the profile the seed also
   syncs the libraries into Kodi's databases (30 songs, 7 albums, 5 artists in
   `MyMusic*.db`); tests of other add-ons count on those rows.
3. The skin's own setup, e.g. Nightcity's `tools/kodidev_setup.py` (TMDb Helper,
   the skin in `guisettings.xml`), then `./kdev seed --extras` once more and
   `./kdev down`.
4. Only now the pools: `./kdev pool up` for the skin, `KDEV_POOL=NAME ./kdev pool
   up N --addon DIR --skin DIR` for an add-on's pools. A pool made earlier keeps
   its old template: `KDEV_POOL=NAME ./kdev pool remove --yes`, then up again.

`kdev up` checks two things that broke a first setup: a data folder Docker made
as root before kdev did (it gives it back to you), and add-on dependencies Kodi
could not install (it stops and names the log).

## Test data

Two steps, both idempotent: run them again and they add what is missing and
leave the rest (other media, libraries, played state) alone.

```sh
./kdev seed                     # base: users, Movies, Shows, Music
./kdev seed --extras            # base plus the extras of the default pool's template
./kdev seed --extras pool,mixed # and the libraries Mixed and Home
./kdev -i NAME seed --extras    # the same on an instance
```

### Base seed

`./kdev seed` writes everything it created to `data/seed.json`.

- Jellyfin admin `admin` / `admin`, an API key `kodi-dev` for scripts
- Users `tester` / `tester` and `nopass` (no password)
- Libraries `Movies` (Kdev Alpha, Kdev Beta) and `Shows` (Kdev Show, S01E01-03).
  Clips are 10 minutes of test pattern with a tone, generated with ffmpeg,
  metadata comes from `.nfo` files (no internet lookups). Ten minutes because
  Jellyfin ignores resume positions in items shorter than 5 minutes.
- Library `Music` in `media/music/<artist>/<album>/`: 4 artists, 7 albums,
  30 tracks (`MUSIC` in `kdev`). Each track is 40 seconds of its own tone (MP3),
  tagged with title, artist, album artist, album, track number, year and genre;
  each album has a `cover.jpg` with its title, each artist a `folder.jpg` and
  a `backdrop.jpg`. Jellyfin reads the tags only (no internet lookups).

  | Artist        | Genre     | Albums (year, tracks)                                    |
  |---------------|-----------|----------------------------------------------------------|
  | Neon Drift    | Synthwave | Afterglow Avenue (2019, 5), Pulse City (2022, 4)         |
  | Chrome Saints | Rock      | Rust and Glory (2016, 6), Signal Lost (2021, 3)          |
  | Kaito Mori    | Ambient   | Tidal Code (2020, 4)                                     |
  | The Low Orbit | Jazz      | Blue Satellite (2018, 3), Night Shift Sessions (2023, 5) |

- `seed.json` has the library ids (`libraries`) and the ids of movies, shows,
  episodes and albums by name (`items`).
- With Jellyfin for Kodi in the Kodi profile and Kodi running, the seed syncs
  the three libraries into Kodi's library (`MyVideos*.db`, `MyMusic*.db`),
  see below.

### Extras

`./kdev seed --extras [SET,...]` runs the base seed and adds the sets named
(`pool` without a name). Extras are `.nfo` files and hard links to the clip of
Kdev Alpha, so they take no video of their own and no ffmpeg run; metadata
comes from the `.nfo` files only. `extra_media()` in `kdev` has them all.

- `pool`: what the default pool's template holds beyond the base seed, and
  what the e2e tests of Jellybear and Nightcity read.
  - Library `Bulk` (`media/bulk`): 1000 movies `Bulk 0000 (1950)` to
    `Bulk 0999 (1969)`, year 1950 + n mod 70, genres `Drama` and `G<n mod 20>`,
    studio `Studio <n mod 30>`, tag `T<n mod 10>`, five actors `Actor <k>` with
    roles `Role 0` to `Role 4` (400 actors in all, k from 3n on). Jellybear's
    big folder and filter tests open it.
  - Library `BulkShows` (`media/bulkshows`): 40 shows `BulkShow 00` to `39`,
    genre `Comedy`, two seasons of ten episodes each, five actors per show and
    per episode.
  - `The Matrix (1999)` in `Movies` and `Breaking Bad` (S01E01-03) in `Shows`,
    with their IMDb, TMDb (and TVDB) ids, so TMDb Helper finds them: cast,
    crew and ratings come from TMDb online, kdev stores none.
- `mixed`: libraries Jellyfin for Kodi does not sync, for browsing by hand.
  - `Mixed` (`media/mixed`, no content type): loose clips, `Dolby/` with five,
    `clips/` and `trailers/`, a Blu-ray folder (`BD Demo/BDMV`) and a DVD folder
    (`DVD Demo/VIDEO_TS`, empty `.IFO` files).
  - `Home` (`media/home`, home videos): `Beach.mkv` and `sub/Party.mkv`.

The extra libraries go into `seed.json` (`libraries`) with the base ones, and
a plain `./kdev seed` keeps them there. With Jellyfin for Kodi in the Kodi
profile and Kodi running, its sync takes in Bulk and BulkShows as well, not
Mixed and Home. On a fresh instance `seed --extras pool,mixed` took about
three minutes, the base clips and Jellyfin's scan included.

A new default pool from scratch:

```sh
./kdev up && ./kdev seed --extras     # then the add-ons a test suite needs, e.g. the
                                      # skin's tools/kodidev_setup.py
./kdev down
./kdev pool up --from data            # the template is a copy of data/
```

Not in the extras: what an add-on's own tools add to a worker (Jellybear's
`Music Videos` and `Scratch` libraries), and what tests leave behind in a
template they ran on.

### Add-on profiles

`profiles/<addon id>.py` is applied by `./kdev seed` for `ADDON_ID` and for
every other add-on in the Kodi profile that has one, while Kodi is stopped.
It gets the `kdev` module and the seed data and prepares the add-on, e.g. logs
it in as `kdev.kodi_user()` (`tester` unless `KDEV_USER` says otherwise).
`profiles/plugin.video.jellycon.py` writes JellyCon's settings and
`auth.json`, so Kodi starts logged in without any dialogs.
`profiles/plugin.video.jellyfin.py` signs Jellyfin for Kodi in (`data.json`,
server and user settings) and turns off its first start questions; once Kodi
runs again, its `started()` hook (run by `kdev seed` for every profile that has
one) syncs the seeded libraries the add-on does not sync yet.

## kdev commands

```sh
./kdev up | down | wait | restart | reset --yes | seed
./kdev -i NAME <command>                               # same on instance NAME (see Instances)
./kdev pool up [N] | down | status | reset | remove --yes   # parallel test pool (see Pool)

# Kodi
./kdev ls 'plugin://plugin.video.jellycon/'            # list a directory (runs the plugin)
./kdev rpc Player.GetActivePlayers                     # any JSON-RPC method
./kdev rpc Player.Open '{"item":{"file":"plugin://..."}}'
./kdev action down down select contextmenu back        # remote control input
./kdev builtin 'RunPlugin(plugin://...)'               # Kodi builtin, executed directly
./kdev screenshot [name]                               # prints the PNG path
./kdev log [-n 50] [-g pattern] [-a]                   # log of the current Kodi run

# Jellyfin
./kdev userdata tester 'Kdev Alpha'                    # played state + resume position
./kdev user tester [enable|disable]                    # e.g. to provoke 401s
./kdev jf GET /Users                                   # any API call with the admin key
./kdev plex GET /library/sections                      # Plex API call (KDEV_PLEX=1)

# Fault injection (add-on must use http://faultproxy:8096 as server address)
./kdev fault add 'IncludeItemTypes=Movie' --times 1    # answer with 500 once
./kdev fault add '^/system/info$' --method GET --status 503
./kdev fault add 'PlayedItems' --drop --times 4        # close the connection, no answer
./kdev fault add '/Sessions/Playing' --delay 30        # pass on after 30 s (read timeout)
./kdev fault add 'IncludeItemTypes=Audio' --delay 8 --times 1  # hold one request, e.g. to quit Kodi mid-sync
./kdev fault add '/MediaSegments/' --body '{"Items":[]}'   # canned answer (200, JSON)
./kdev fault show | clear                              # rules and requests they hit
```

`python3 -m unittest discover tests` runs kdev's unit tests (no Docker needed).

## Instances

Several environments can run side by side, e.g. for agents testing different
add-ons or branches at the same time. `-i NAME` (or `KDEV_INSTANCE=NAME`) puts
any command on instance NAME: its own compose project `kodi-dev-NAME`, data
folder `instances/NAME/data/` and host ports. The default environment
(`data/`, project `kodi-dev`) stays as it is.

```sh
./kdev -i b reset --yes          # create, start and seed instance b
./kdev -i b rpc JSONRPC.Ping     # every command takes -i
./kdev instances                 # all environments, state and ports
./kdev -i b remove --yes         # stop it and delete its data
```

- Ports come from a free slot k: Jellyfin 8096+10k, fault proxy 8097+10k,
  JSON-RPC 8080+10k, VNC 5900+k, written to `instances/NAME/ports.env`. A slot
  is free when no instance of this checkout has it and none of its ports is
  taken by an instance of another git worktree of kodi-dev or published by a
  running container.
- `instances/NAME/.env` overrides `.env` for that instance, e.g. another
  `ADDON_DIR`/`ADDON_ID`. `compose.override.yaml` applies to all instances;
  `instances/NAME/compose.yaml` is added on top for that instance only, e.g. to
  mount a git worktree of a skin instead of the main checkout (same target path
  replaces the mount).
- Add-on sources are mounted live into every instance: two instances on
  different branches of one add-on need two checkouts (e.g. a git worktree).
- One instance takes about 0.7 GB RAM; Kodi uses about 2 cores while it plays and renders
  at about 95 fps (`KODI_LP_THREADS`, default 2 software GL threads; with all cores Kodi
  renders at 360 fps on 11 cores, since nothing throttles it on Xvfb).
- `KODI_FPS_CAP` (default 30) caps Kodi's frames a second (`kodi/swapcap.c`, loaded with
  LD_PRELOAD around the buffer swap); 0 turns it off. A number in `temp/fps_cap` of an
  instance's Kodi folder overrides it while the file exists (read every 0.25 s).
- `KODI_GDB=1` runs Kodi under gdb: the stack trace of a crash goes to `temp/kodi-gdb.log` of
  the instance's Kodi folder (this box allows no core files, so Kodi's own crash log has none).
  Slower; for hunting a crash, e.g. `KODI_GDB=1 ./kdev pool up 6`.
- Each Docker daemon only sees its own containers, but `/workspaces` may be
  shared between machines or devcontainers: there, instances also keep the
  data folders apart.
- `perf/` works on the default environment only.

## Pool

A pool runs one test suite on several environments at once: N workers
(instances `pool-0` to `pool-N-1`), each a full environment with its own
Jellyfin, fault proxy and Kodi, so tests that change the library, played state
or server settings on one worker never reach another.

```sh
./kdev pool up                   # N from free memory, see below
./kdev pool up 4                 # or KDEV_POOL_SIZE=4
./kdev pool up --skin /workspaces/kodi-skin-retrowave-home   # mount a worktree in every worker
./kdev pool status               # workers, ports, memory (RSS) per container
./kdev -i pool-2 log -g ERROR    # every instance command works on a worker
./kdev pool reset                # new copies of the template for all workers
./kdev pool down                 # stop, keep data
./kdev pool remove --yes         # delete the workers and their data (and the template, see below)
```

- On first use the pool copies a seeded data folder (default `data/`, or
  `--from DIR`, e.g. `instances/b/data`) as its template in
  `instances/pool/data`: Jellyfin config, media (hard links), the Kodi profile
  (`kodi-template`, without screenshots, logs and `addons/packages`) and
  `seed.json`, taken together so the Kodi library matches the server, the
  music library included. That
  environment must be stopped for the copy. To take a newer one, `pool remove
  --yes` and `pool up --from DIR` again; for the default pool `pool remove --yes
  --template`: without `--template` the default pool keeps its template, the
  environment every other pool copies (`kdev seed --extras` makes its media
  and libraries again, see [Extras](#extras), not its add-ons). A pool of its
  own (`KDEV_POOL=NAME`) always loses its template.
- `pool up` checks the template's `seed.json` against what `kdev seed` writes
  today (admin token and API key, users, the libraries Movies, Shows and Music,
  a music album) and stops with what is missing, before a test run fails on it
  file by file. A seed from an older kdev lacks the libraries and the music.
- A worker starts as a copy of the template; the add-on profiles sign it in as
  `tester` on its own Jellyfin, and their `worker()` hooks set what a worker starts
  with beyond the copy (`profiles/skin.nightcity.py`: every skin setting at its
  default, see there). `pool reset` (or `kdev -i pool-K reset --yes` for one
  worker) copies the template again, and so does `pool up` for a worker whose
  `seed.json` is not the template's (left over from an older template).
- Workers have the mounts of the default setup (`.env`, `compose.override.yaml`).
  `--skin DIR` (or `--addon DIR`, repeatable) mounts DIR as the add-on its
  `addon.xml` names, in all workers until the next `pool up` with mounts.
- N, when not given: (MemAvailable - 1.5 GB reserve) / 1.0 GB per worker, at
  most cores / 2 and 8, at least 1. A running pool counts as available, so
  `pool up` again keeps its size. `pool up` prints the calculation, `pool
  status` the current one.
- A worker's Kodi with Arctic Fuse or Retrowave and a library of 1000 movies
  takes 500 to 600 MB, its Jellyfin about 330 MB, a fault proxy 15 MB.

Two pools can run side by side: `KDEV_POOL=NAME` (lower case letters, digits, `-`) selects one
of its own, with workers `NAME-0`, `NAME-1`, ..., its own template in `instances/NAME/data`,
ports and compose projects. Unset or `1` is the default pool. Every `kdev pool` command takes
it, e.g. `KDEV_POOL=e2e ./kdev pool up 4 --skin DIR`. Without `--from` such a pool copies the
default pool's template (`instances/pool/data`) when it is seeded: that is the environment the
tests run on, with the extras of `kdev seed --extras` (Bulk, The Matrix), while `data/` may hold an
older seed. In another git worktree of kodi-dev (it has no `instances/pool` of its own) that is
the default pool of the main checkout. A template whose seed lacks what `pool up` checks is
passed over. A second pool shares the CPU with the
first, so give each fewer workers. In another git worktree of kodi-dev pick a name no other
checkout uses: the compose projects are named after the instance, and only the ports are
checked across worktrees.

A test run holds `instances/NAME/run.lock` (an exclusive flock, taken by the skin's
`tests/e2e/conftest.py`) while it runs: a second run on the same pool fails at once, and so do
`pool up`, `down`, `reset` and `remove` until the run ends; `pool status` names the holder. A
run that was killed drops the lock with its process.

pytest with pytest-xdist, one xdist worker per Kodi, e.g. the skin's e2e
suite (its `tests/e2e/conftest.py` maps worker `gwK` to `pool-K` when
`KDEV_POOL` is set):

```sh
KDEV_POOL=1 pytest tests/e2e -m e2e -n auto --dist loadfile
```

## Fault injection

`faultproxy` passes every request through to Jellyfin unless it matches a rule
from `kdev fault add`. A rule answers with a status (`--status`, default
500), a canned body (`--body TEXT`, status 200 unless `--status` is given,
`--content-type` defaults to `application/json`), drops the connection
(`--drop`) or delays the request (`--delay`). MATCH is a regular expression
searched in the request path including the query string, ignoring case. The
first matching rule wins.
Rules live in `data/faults/faults.json`, are read on every request and counted
down with `--times`; hits are logged to `data/faults/faults.log` (emptied by
`kdev fault clear`). WebSocket connections and chunked request bodies are
piped through unchanged.

Each request gets its own upstream connection, so every request is checked
even when the client keeps its connection open.

To wait for a delayed request before acting, poll the log:
`until ./kdev fault show | grep -q DELAY; do sleep 0.5; done`.

To route an add-on through it, set its server address to
`http://faultproxy:8096` (from the host: `http://localhost:8097`). For Plex
(`KDEV_PLEX=1`): `http://faultproxy:32400`, no host port, see [Plex](#plex).

Watch Kodi live with a VNC client on `localhost:5900` (no password) of the
machine running Docker.

## Multiple add-ons

`compose.yaml` mounts one add-on. For more, add a `compose.override.yaml`
(git-ignored):

```yaml
services:
  kodi:
    volumes:
      - /path/to/other.addon:/home/kodi/.kodi/addons/other.addon.id
```

Every mounted folder needs an `addon.xml`. Add-ons that generate it (JellyCon,
Jellyfin for Kodi: `python build.py`) keep it git-ignored, so a fresh clone or
`git worktree` has none: copy it over. Without it Kodi logs "Unable to find
plugin" and disables the add-on; enable it again with
`./kdev rpc Addons.SetAddonEnabled '{"addonid":"<id>","enabled":true}'`.

### Jellyfin for Kodi (plugin.video.jellyfin)

`kdev seed` signs it in as `tester` (profile) and syncs `Movies`, `Shows`
and `Music` into Kodi's library: it marks the first start as done (no library
choice, Kodi Sync Queue check off, add-on paths, music on), drops an
interrupted sync, starts Kodi, waits for the add-on and runs
`mode=synclib` with the libraries that are not in its `sync.json` whitelist
yet, then waits until they are. Libraries synced before (e.g. by hand) stay.
That needs Kodi running during `kdev seed` (`kdev up` first).

To sign in by hand instead (VNC, or `kdev action`): server
`http://jellyfin:8096` (or `http://faultproxy:8096` for fault injection),
"Manual login", `tester` / `tester`. Its state lives in
`data/kodi/userdata/addon_data/plugin.video.jellyfin/` and in `Database/jellyfin.db`, the synced items in `MyVideos*.db` and
`MyMusic*.db`.

- An interrupted full sync stays in `sync.json` (`Libraries`,
  `RestorePoint`). The next start asks "Resume the previous sync?", and until
  that is answered every new sync is refused with "A sync is already running".
  To start clean, stop Kodi (`docker compose stop kodi`), empty both keys and
  start it again (`kdev restart` starts a stopped Kodi), or run `kdev seed`.
- `RunPlugin(plugin://plugin.video.jellyfin/?mode=synclib&id=<library id>)`
  adds and syncs a library, `mode=updatelib` updates one, `mode=removelib`
  removes it. Library ids: `./kdev jf GET /Library/VirtualFolders` (`ItemId`)
  or `libraries` in `seed.json`. Kodi splits builtin parameters at commas:
  several ids go as `id=<id>%2C<id>`.
- Unit tests and linters run outside Docker: `pip install pytest black flake8`
  into a venv, then `pytest`, `black --check .`, `flake8` in the checkout.

## Plex

A Plex Media Server for PlexKodiConnect (PKC), off unless asked for: without
`KDEV_PLEX=1` there is no Plex container, no image download and nothing waits
for it. With it (in `.env`, an instance's `.env` or the environment), `kdev up`
starts the `plex` service too (compose profile `plex`) and waits for it; Kodi
does not depend on it. `kdev down` always stops it.

```sh
# instances/plex/.env (or .env)
ADDON_DIR=/workspaces/plexkodiconnect
ADDON_ID=plugin.video.plexkodiconnect
KDEV_PLEX=1

./kdev -i plex up
./kdev -i plex seed                                    # Plex libraries, PKC profile, waits for PKC's sync
./kdev -i plex seed --plex-movies 5000 --plex-shows 50 --plex-seasons 2 --plex-episodes 10
./kdev -i plex plex GET /library/sections              # any Plex API call
```

- The server is not claimed and has no plex.tv account. The Docker networks may
  use it without a token (`ALLOWED_NETWORKS`), but only under an IP address or
  its own host name: add-ons use `http://kdev-plex:32400` (Plex answers 401 for
  `plex:32400`, DNS rebinding protection). From the host: port `PLEX_PORT`
  (32400, instance k: 32400+10k). Its data is in `data/plex/`.
- `kdev seed` creates the libraries `Movies` and `TV Shows` (agent "Personal
  Media", no internet lookups: titles from the file names, posters from
  `poster.jpg`; movies are of subtype `clip`), turns off Plex's background
  analysis, scans and waits until Plex has every file. Plex has its own media
  folder, `data/plex/media/`: Kdev Alpha, Kdev Beta and Kdev Show as hard links
  to the Jellyfin media, plus the synthetic library.
- `--plex-movies N` and `--plex-shows N` (with `--plex-seasons`, default 1, and
  `--plex-episodes` per season, default 10) make the synthetic library exactly
  that size, more items are deleted; without them it stays as it is. Every item
  is a copy of one 2 s clip (6 KB; Plex takes hard links to one file for a
  single item) and a hard-linked poster. Plex scans about 15 items a second.
- `seed.json` has `plex`: address, machine identifier, library keys, counts.
- The fault proxy also listens in front of Plex, on `http://faultproxy:32400`
  (`compose.plex.yaml`, added only with `KDEV_PLEX=1`). It sends Plex's own
  host name as `Host`. Rules are the same as for Jellyfin, in the same file,
  and `kdev fault show` prints Plex hits with `PLEX` in front, e.g.
  `./kdev fault add '/library/sections/\d+/all.*X-Plex-Container-Start=200' --times 1`.
  `KDEV_PLEX_FAULTPROXY=1` makes the PKC profile use that address.
- Plex does not fetch artwork from private addresses (error -42): test images
  must be local files next to the media.
- The pool does not include Plex: workers never start one.

### PlexKodiConnect (plugin.video.plexkodiconnect)

`profiles/plugin.video.plexkodiconnect.py` connects PKC without its setup
wizard: server `kdev-plex:32400` with name and machine identifier, a user name
and no token (no plex.tv sign-in), install questions answered (add-on paths,
no music, no FanArtTV), the library choice made for this server (all
libraries), a device id (PKC asks for a Kodi restart when it makes one), and
what PKC's setup would otherwise add and restart Kodi for (the "Masterlock"
sources in `sources.xml`, `cleanonupdate` off in `advancedsettings.xml`). It
also installs PKC's helper add-ons (`plugin.video.plexkodiconnect.movies`,
`.tvshows`, from PKC's GitHub repository, they are not in Kodi's) and TMDb's
movie scraper 3.x from the Kodi repository (Debian's Kodi ships 1.3.1, which
PKC refuses). Once Kodi runs, `started()` waits for PKC's sync at Kodi start
and prints how long it took (from `kodi.log`) and how many movies and episodes
PKC put into `MyVideos*.db`.

Artwork caching (`enableTextureCache`) stays off: PKC would set a password on
Kodi's web server, and kdev's JSON-RPC calls have none.

## Testing tips

- Read Kodi's databases from the host with `sqlite3`, e.g.
  `data/kodi/userdata/Database/MyVideos131.db`. Rows of a transaction that is
  still open are not visible there yet. To change them, stop Kodi first.
- `kdev log` shows the current Kodi run only; `kdev log -a` includes the
  previous one (`kodi.old.log`), which is where an exit or crash ends up after
  `kdev restart`.
- `kdev screenshot NAME` takes a name, not a path; it prints where the PNG is.
- `kdev user tester disable` makes JellyCon show its "login rejected" dialog;
  after enabling the user again, `kdev seed` refreshes JellyCon's login.
- Media you add for a test (folders under `data/media/`, extra libraries)
  stays until removed: delete the folder, then
  `./kdev jf POST /Library/Refresh`, or the library with
  `./kdev jf DELETE '/Library/VirtualFolders?name=<name>'`.

## Performance measurements

`perf/` measures Kodi with the Arctic Fuse 3 skin and the TMDb Helper service:

1. `perf/setup_skin.py` copies the local checkouts of the skin, TMDb Helper
   and Skin Variables into `data/kodi/addons` and downloads what they need.
2. `perf/install_hook.sh` adds a timing hook to the TMDb Helper copy. It logs
   `PERF` lines with the Kodi API calls of the service and how long they took.
3. `./kdev restart`, then switch the skin to Arctic Fuse 3.
4. `perf/run.py SCENARIO [--service on|off]` runs a scenario (`idle-home`,
   `scroll-movies`, `settings`) for 60 s and prints Kodi's CPU per thread
   group, the frame rate and the service's API timings. `perf/matrix.sh` runs
   all of them with the service off and on, twice.

`perf/run.py` keeps the Jellyfin add-ons disabled through
`data/kodi/temp/kodi-dev-keep-disabled`; delete that file to get them back.
`perf/plugin.video.kodidev.slowwidget` is a widget source that answers after
`?delay=` seconds, to see a skin's loading indicators.

## Installing on a desktop Kodi

`tools/install-kodi-addons.sh` puts add-on zips into the Kodi of the machine
it runs on, the real one, not a kdev instance, and starts Kodi: the Flatpak
Kodi (`tv.kodi.Kodi`) on Linux, `Kodi.app` on a Mac (`/Applications`, else
`~/Applications`, or `KODI_APP=/path/Kodi.app`; started with `open -a`). On
a Mac it runs with the system's bash 3.2 and BSD tools, it needs `python3`
(the Command Line Tools have it). Run it in the folder with the zips (the
build output, e.g. `/dist`):

```
tools/install-kodi-addons.sh                       # every plugin.*.zip and skin.*.zip here, the highest version of each
tools/install-kodi-addons.sh A.zip B.zip           # only these
tools/install-kodi-addons.sh --skin confuse        # and switch the skin
tools/install-kodi-addons.sh --lang ja             # and the language (downloaded if missing)
```

It quits a running Kodi first, enables what it installed in Kodi's add-on
database (Kodi registers an add-on it finds on disk as disabled) and writes
skin, language and fontset into `guisettings.xml`; TMDb Helper gets the
same language for its lookups. `--help` lists it all.
`tests/test_install_script.py` runs it against a fake Linux and a fake Mac
home; `INSTALL_TEST_BASH=/path/bash` runs it with another bash, e.g. 3.2 in
`docker run --rm -v "$PWD":/w -w /w bash:3.2 sh -c 'apk add -q python3 &&
INSTALL_TEST_BASH=/usr/local/bin/bash python3 -m unittest tests.test_install_script'`.

## Known quirks

- Kodi waits for add-on service threads on exit and kills each service after
  5 seconds. JellyCon always, and Jellyfin for Kodi right after start, take
  that long, so with both mounted Kodi can need more than 20 seconds to exit.
  `kdev restart` then kills it (it says so); nothing is lost but the log tail.
- Seeking lands on keyframes, which are up to 25 s apart in the test clips.
