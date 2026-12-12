#!/bin/bash
# Installs add-on zips into the Kodi of this machine, then starts Kodi: the Flatpak Kodi on Linux,
# Kodi.app on a Mac (/Applications, else ~/Applications; KODI_APP=/path/Kodi.app for another one).
# A running Kodi is asked to quit first; add-on settings (addon_data) stay untouched.
#
#   ./install-kodi-addons.sh                 every plugin, skin and font with a zip in the current directory
#                                            (plugin.*.zip, skin.*.zip, resource.font.*.zip), each from its newest zip: the
#                                            highest version in its addon.xml, compared as Kodi does
#                                            (1:2.2.0-13 above 3.0, 0.4.93~beta4 below 0.4.93), the
#                                            latest modification time among equal ones. Id and version
#                                            come from the zip, not its name. Not PlexKodiConnect
#                                            (plugin.video.plexkodiconnect*): it replaces the video
#                                            library on its first start, so only when its zip is given.
#   ./install-kodi-addons.sh A.zip [B.zip]   only these zips, any add-on: its id is the folder in the
#                                            zip that holds addon.xml. A name that is no file is a
#                                            prefix: of the zips starting with it, the newest as above
#                                            (highest version, then latest modification time), e.g.
#                                            skin.nightcity or /dist/plugin.video.jellybear. They
#                                            must all hold the same add-on.
#   --skin NAME                              also switch Kodi to this skin, with either of the above:
#                                            nightcity, confuse or a full id like skin.estuary. The skin
#                                            has to be installed or among the zips.
#   --lang CODE                              also start Kodi in this language, with any of the above:
#                                            de, fr, es, it, pl, ja, en, or a full code like pt_br or
#                                            de_de. A language Kodi does not have yet is downloaded
#                                            from mirrors.kodi.tv for the installed Kodi version.
#                                            Japanese, Chinese and Korean switch the skin's fonts to
#                                            Nightcity's fonts for all languages of their region when
#                                            its add-on (resource.font.nightcity.jp, .sc, .tc) is
#                                            installed, else to Arial (Kodi's own font with those
#                                            scripts); any other language keeps Nightcity's fonts for
#                                            all languages, else goes back to Default. TMDb Helper, when installed,
#                                            looks titles up in the same language (English: en-US,
#                                            TMDb's own).
#
# An add-on whose installed files already equal its zip, byte for byte, is left alone, and settings
# and the add-on database are only written where they change: no writes for nothing.
#
# Kodi registers an add-on it finds on disk as disabled, so every add-on installed here is enabled
# in Kodi's add-on database as well.
#
# Bash 3.2 as macOS has it: no associative arrays, no ${x,,}, no "${a[@]}" of an empty array.
set -euo pipefail

if [ "$(uname -s)" = Darwin ]; then
    MAC=1
    if [ -z "${KODI_APP:-}" ]; then
        KODI_APP=/Applications/Kodi.app
        [ -d "$KODI_APP" ] || [ ! -d "$HOME/Applications/Kodi.app" ] || KODI_APP=$HOME/Applications/Kodi.app
    fi
    DATA="$HOME/Library/Application Support/Kodi"
else
    MAC=
    APP=tv.kodi.Kodi
    DATA="$HOME/.var/app/$APP/data"
fi
ADDONS="$DATA/addons"

kodi_running() {
    if [ -n "$MAC" ]; then
        pgrep -x Kodi >/dev/null
    else
        flatpak ps --columns=application | grep -qx "$APP"
    fi
}

stop_kodi() {
    kodi_running || return 0
    echo "Stopping Kodi..."
    if [ -n "$MAC" ]; then
        # as Cmd-Q: Kodi saves its settings
        osascript -e 'tell application "Kodi" to quit' >/dev/null 2>&1 || pkill -TERM -x Kodi || true
    else
        pkill -TERM -x kodi.bin || true  # it saves its settings on TERM; flatpak kill would not let it
    fi
    for _ in $(seq 1 40); do
        kodi_running || return 0
        sleep 0.5
    done
    echo "Kodi did not quit within 20 s, nothing was changed. Close it and run this again." >&2
    exit 1
}

# whether the installed copy of an add-on holds exactly the files of its zip, byte for byte;
# Python's caches (__pycache__, .pyc) that Kodi writes next to an add-on's code do not count
addon_matches() {
    [ -d "$ADDONS/$1" ] || return 1
    python3 - "$ADDONS/$1" "$1" "$2" <<'PY'
import os, sys, zipfile, zlib
folder, addon_id, zip_path = sys.argv[1:4]
prefix = addon_id + '/'
with zipfile.ZipFile(zip_path) as z:
    wanted = {i.filename[len(prefix):]: i for i in z.infolist()
              if i.filename.startswith(prefix) and not i.is_dir() and i.filename != prefix}
on_disk = set()
for root, dirs, names in os.walk(folder):
    dirs[:] = [d for d in dirs if d != '__pycache__']
    for name in names:
        if not name.endswith('.pyc'):
            on_disk.add(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, '/'))
if on_disk != set(wanted):
    sys.exit(1)
for name, info in wanted.items():
    path = os.path.join(folder, name)
    if os.path.getsize(path) != info.file_size:
        sys.exit(1)
    crc = 0
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            crc = zlib.crc32(block, crc)
    if crc != info.CRC:
        sys.exit(1)
PY
}

install_addon() {
    local id=$1 zip=$2 tmp
    if addon_matches "$id" "$zip"; then
        echo "$id is up to date with $zip"
        return 0
    fi
    tmp=$(mktemp -d "$DATA/.install.XXXXXX")
    python3 -m zipfile -e "$zip" "$tmp"
    if [ ! -f "$tmp/$id/addon.xml" ]; then
        rm -rf "$tmp"
        echo "$zip has no $id/addon.xml, $id stays as it was." >&2
        return 1
    fi
    rm -rf "${ADDONS:?}/$id"  # all of it: files a new version no longer has must go too
    mv "$tmp/$id" "$ADDONS/$id"
    rm -rf "$tmp"
    echo "Installed $zip"
}

# the add-ons to install: ids and their zips side by side (bash 3.2 has no associative arrays)
ids=()
files=()
zip_of() {
    local i
    for ((i = 0; i < ${#ids[@]}; i++)); do
        [ "${ids[$i]}" != "$1" ] || { echo "${files[$i]}"; return 0; }
    done
}
add_zip() {
    ids+=("$1")
    files+=("$2")
}

# the add-on id of a zip: the top folder that holds addon.xml
zip_id() {
    python3 - "$1" <<'PY'
import sys, zipfile
try:
    names = zipfile.ZipFile(sys.argv[1]).namelist()
except (OSError, zipfile.BadZipFile) as e:
    sys.exit(f'{sys.argv[1]}: {e}')
ids = sorted({n.split('/')[0] for n in names if n.count('/') == 1 and n.endswith('/addon.xml')})
if len(ids) != 1:
    sys.exit(f'{sys.argv[1]}: no single add-on folder with addon.xml in it')
print(ids[0])
PY
}

# the newest zip of each plugin and skin among the zips given, as "id<tab>zip" lines;
# with --any first, of every add-on, PlexKodiConnect included (a prefix the user gave)
newest_zips() {
    python3 - "$@" <<'PY'
import os, re, sys, zipfile, xml.etree.ElementTree as ET

def component(a, b):
    # CAddonVersion::CompareComponent of Kodi (xbmc/addons/AddonVersion.cpp): Debian style,
    # ~ sorts before anything, even the end
    i = j = 0
    while i < len(a) and j < len(b):
        while i < len(a) and j < len(b) and not a[i].isdigit() and not b[j].isdigit():
            if a[i] != b[j]:
                if a[i] == '~':
                    return -1
                if b[j] == '~':
                    return 1
                return -1 if a[i] < b[j] else 1
            i += 1
            j += 1
        if i < len(a) and j < len(b) and (not a[i].isdigit() or not b[j].isdigit()):
            if a[i] == '~':
                return -1
            if b[j] == '~':
                return 1
            return -1 if a[i].isdigit() else 1
        na = re.match(r'\d*', a[i:]).group()
        nb = re.match(r'\d*', b[j:]).group()
        if int(na or 0) != int(nb or 0):
            return -1 if int(na or 0) < int(nb or 0) else 1
        i += len(na)
        j += len(nb)
    if i >= len(a) and j >= len(b):
        return 0
    if i < len(a):
        return -1 if a[i] == '~' else 1
    return 1 if b[j] == '~' else -1

def parts(version):
    epoch, _, rest = version.rpartition(':') if ':' in version else ('0', '', version)
    upstream, _, revision = rest.partition('-')
    return int(epoch or 0), upstream, revision

def compare(a, b):
    (ea, ua, ra), (eb, ub, rb) = parts(a), parts(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return component(ua, ub) or component(ra, rb)

any_addon = sys.argv[1:2] == ['--any']
best = {}
for path in sys.argv[2 if any_addon else 1:]:
    try:
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.count('/') == 1 and n.endswith('/addon.xml')]
        if len(names) != 1:
            raise ValueError('no single add-on folder with addon.xml in it')
        root = ET.fromstring(z.read(names[0]))
    except (OSError, zipfile.BadZipFile, ValueError, ET.ParseError) as e:
        print(f'{path} is skipped: {e}', file=sys.stderr)
        continue
    addon, version = names[0].split('/')[0], root.get('version', '0')
    if not any_addon and not addon.startswith(('plugin.', 'skin.', 'resource.font.')):
        continue
    if not any_addon and addon.startswith('plugin.video.plexkodiconnect'):
        # PlexKodiConnect replaces the video library on its first start: only when its zip is given
        print(f'{path} is skipped: PlexKodiConnect only when its zip is given', file=sys.stderr)
        continue
    key = (version, os.path.getmtime(path))
    if addon in best:
        old = best[addon][0]
        order = compare(version, old[0]) or (key[1] > old[1]) - (key[1] < old[1])
        if order <= 0:
            continue
    best[addon] = (key, path)
for addon in sorted(best):
    print(f'{addon}\t{best[addon][1]}')
PY
}

# --skin NAME and --lang CODE anywhere among the arguments; the rest are zips
skin=
lang=
zips=()
while [ $# -gt 0 ]; do
    case $1 in
        --skin) [ $# -ge 2 ] || { echo "--skin needs a name, nothing was changed." >&2; exit 1; }
                skin=$2; shift 2 ;;
        --skin=*) skin=${1#--skin=}; shift ;;
        --lang) [ $# -ge 2 ] || { echo "--lang needs a code, nothing was changed." >&2; exit 1; }
                lang=$2; shift 2 ;;
        --lang=*) lang=${1#--lang=}; shift ;;
        -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d'; exit 0 ;;
        *) zips+=("$1"); shift ;;
    esac
done
case $skin in
    ''|skin.*) ;;
    *) skin=skin.$skin ;;
esac
# de -> resource.language.de_de; en is en_gb, the short codes whose country differs are spelled out
lang=${lang#resource.language.}
lang=$(printf %s "$lang" | tr "[:upper:]" "[:lower:]")
case $lang in
    '') ;;
    en) lang=en_gb ;;
    ja) lang=ja_jp ;;
    ko) lang=ko_kr ;;
    zh) lang=zh_cn ;;
    pt) lang=pt_pt ;;
    [a-z][a-z]_[a-z][a-z]) ;;
    [a-z][a-z]) lang=${lang}_$lang ;;
    *) echo "--lang $lang: not a language code like de or pt_br, nothing was changed." >&2; exit 1 ;;
esac
[ -z "$lang" ] || lang=resource.language.$lang
set -- ${zips[@]+"${zips[@]}"}

# a setting in guisettings.xml, while Kodi is stopped; Kodi starts with it
# a setting of guisettings.xml, empty when it is not there
get_setting() {
    python3 - "$DATA/userdata/guisettings.xml" "$1" <<'PY' 2>/dev/null || true
import sys, xml.etree.ElementTree as ET
setting = next((s for s in ET.parse(sys.argv[1]).getroot().iter('setting') if s.get('id') == sys.argv[2]), None)
print(setting.text or '' if setting is not None else '')
PY
}

# the fontset of Nightcity's fonts for all languages for a language: its region's when that
# add-on is installed, for Korean any installed one (Hangul is in all); empty without one
nightcity_fontset() {
    local regions region
    case $1 in
        resource.language.ja_*) regions=jp ;;
        resource.language.zh_tw|resource.language.zh_hk) regions=tc ;;
        resource.language.zh_*) regions=sc ;;
        *) regions="jp sc tc" ;;
    esac
    for region in $regions; do
        if [ -f "$ADDONS/resource.font.nightcity.$region/addon.xml" ]; then
            echo "Nightcity all languages $(printf %s "$region" | tr "[:lower:]" "[:upper:]")"
            return
        fi
    done
}

set_setting() {
    local file="$DATA/userdata/guisettings.xml"
    mkdir -p "$DATA/userdata"
    python3 - "$file" "$1" "$2" <<'PY'
import os, sys, xml.etree.ElementTree as ET
path, key, value = sys.argv[1:4]
if os.path.exists(path):
    tree = ET.parse(path)
    root = tree.getroot()
else:
    root = ET.Element('settings', version='2')
    tree = ET.ElementTree(root)
setting = next((s for s in root.iter('setting') if s.get('id') == key), None)
if setting is not None and setting.text == value and setting.get('default') is None:
    sys.exit(0)  # already so: no write
if setting is None:
    setting = ET.SubElement(root, 'setting', id=key)
setting.attrib.pop('default', None)  # marked as Kodi's default, the value would not count
setting.text = value
tree.write(path, encoding='utf-8')
PY
}

# enable add-ons in Kodi's add-on database (the newest Addons<n>.db); one Kodi has not seen yet is
# entered as installed and enabled, so its scan on start leaves it that way
tmdbhelper_language() {
    # TMDb Helper's "language" setting is an index into its LANGUAGES (tmdbhelper/lib/addon/consts.py,
    # read from the installed copy so the two cannot drift): Kodi's de_de is TMDb's de-DE, a
    # country TMDb lacks takes the first of that language, English stays en-US
    local consts="$ADDONS/plugin.video.themoviedb.helper/resources/tmdbhelper/lib/addon/consts.py"
    [ -f "$consts" ] || return 0
    python3 - "$consts" "$DATA/userdata/addon_data/plugin.video.themoviedb.helper/settings.xml" "$1" <<'PY'
import ast, os, re, sys, xml.etree.ElementTree as ET
consts, path, code = sys.argv[1:4]
match = re.search(r'^LANGUAGES = (\([^)]*\))', open(consts, encoding='utf-8').read(), re.M)
if not match:
    sys.exit(0)
languages = ast.literal_eval(match.group(1))
lang, _, country = code.partition('_')
wanted = 'en-US' if lang == 'en' else '{}-{}'.format(lang, country.upper())
if wanted not in languages:
    wanted = next((l for l in languages if l.startswith(lang + '-')), None)
if wanted is None:
    print('TMDb Helper has no {}, its language stays as it was'.format(code))
    sys.exit(0)
if os.path.exists(path):
    tree = ET.parse(path)
    root = tree.getroot()
else:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    root = ET.Element('settings', version='2')
    tree = ET.ElementTree(root)
setting = next((s for s in root.iter('setting') if s.get('id') == 'language'), None)
value = str(languages.index(wanted))
if setting is None or setting.text != value or setting.get('default') is not None:
    if setting is None:
        setting = ET.SubElement(root, 'setting', id='language')
    setting.attrib.pop('default', None)
    setting.text = value
    tree.write(path, encoding='utf-8')
print('TMDb Helper looks up in {}'.format(wanted))
PY
}

enable_addons() {
    python3 - "$DATA/userdata/Database" "$@" <<'PY'
import datetime, pathlib, re, sqlite3, sys
folder, ids = pathlib.Path(sys.argv[1]), sys.argv[2:]
dbs = sorted(folder.glob('Addons*.db'), key=lambda p: int(re.sub(r'\D', '', p.stem) or 0))
if not dbs:
    sys.exit(0)  # a Kodi never started: nothing to enable in yet
con = sqlite3.connect(dbs[-1])
now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
for addon in ids:
    row = con.execute('SELECT enabled, disabledReason FROM installed WHERE addonID=?', (addon,)).fetchone()
    if row is None:
        con.execute('INSERT INTO installed(addonID, enabled, installDate) VALUES(?, 1, ?)', (addon, now))
    elif tuple(row) != (1, 0):
        con.execute('UPDATE installed SET enabled=1, disabledReason=0 WHERE addonID=?', (addon,))
if con.in_transaction:  # only when something changed
    con.commit()
con.close()
PY
}

# the newest zip of a language for the installed Kodi from mirrors.kodi.tv, into a folder
# the major version of the installed Kodi, empty when it is not known
kodi_major() {
    if [ -n "$MAC" ]; then
        python3 - "$KODI_APP/Contents/Info.plist" <<'PY' 2>/dev/null || true
import plistlib, sys
print(plistlib.load(open(sys.argv[1], 'rb')).get('CFBundleShortVersionString', '').split('.')[0])
PY
    else
        flatpak info "$APP" 2>/dev/null | sed -n 's/^ *Version: *\([0-9]*\).*/\1/p' | head -n 1
    fi
}

download_language() {
    local id=$1 dir=$2 major name
    major=$(kodi_major)
    case $major in
        19) name=matrix ;; 20) name=nexus ;; 22) name=piers ;;
        *) name=omega ;;
    esac
    python3 - "https://mirrors.kodi.tv/addons/$name/$id/" "$dir" <<'PY'
import re, sys, urllib.request
url, folder = sys.argv[1:3]
try:
    listing = urllib.request.urlopen(url, timeout=30).read().decode('utf-8', 'replace')
except OSError as e:
    sys.exit(f'{url}: {e}')
zips = sorted(set(re.findall(r'href="([^"/]+\.zip)"', listing)),
              key=lambda n: [int(x) for x in re.findall(r'\d+', n.rsplit('-', 1)[-1])])
if not zips:
    sys.exit(f'{url}: no zip there')
path = f'{folder}/{zips[-1]}'
urllib.request.urlretrieve(url + zips[-1], path)
print(path)
PY
}

if [ -n "$MAC" ] && [ ! -d "$KODI_APP" ]; then
    echo "No Kodi.app in /Applications or ~/Applications (KODI_APP=/path/Kodi.app for another), nothing was changed." >&2
    exit 1
fi

if [ $# -gt 0 ]; then
    # only the zips given; all are checked before Kodi is stopped
    for zip in "$@"; do
        if [ ! -f "$zip" ]; then
            # a prefix: of the zips whose name starts with it, the newest as without arguments
            # (highest version, then latest modification time); they must all be one add-on
            shopt -s nullglob
            matches=("$zip"*.zip)
            shopt -u nullglob
            if [ ${#matches[@]} -eq 0 ]; then
                echo "$zip: no such file and no zip that starts with it, nothing was changed." >&2
                exit 1
            fi
            found=$(newest_zips --any "${matches[@]}")
            if [ -z "$found" ]; then
                echo "$zip: no add-on zip starts with it, nothing was changed." >&2
                exit 1
            fi
            if [ "$(printf '%s\n' "$found" | wc -l)" -gt 1 ]; then
                echo "$zip starts the zips of several add-ons ($(printf '%s\n' "$found" | cut -f1 | paste -sd ' ' -)), nothing was changed." >&2
                exit 1
            fi
            newest=${found#*$'\t'}
            echo "$zip: taking the newest zip that starts with it, $newest"
            zip=$newest
        fi
        id=$(zip_id "$zip") || { echo "Nothing was changed." >&2; exit 1; }
        if [ -n "$(zip_of "$id")" ]; then
            echo "$id is given twice ($(zip_of "$id") and $zip), nothing was changed." >&2
            exit 1
        fi
        add_zip "$id" "$zip"
    done
else
    shopt -s nullglob
    candidates=(plugin.*.zip skin.*.zip resource.font.*.zip)
    shopt -u nullglob
    if [ ${#candidates[@]} -gt 0 ]; then
        while IFS="$(printf '\t')" read -r id zip; do
            add_zip "$id" "$zip"
        done < <(newest_zips "${candidates[@]}")
    fi
    if [ ${#ids[@]} -eq 0 ]; then
        echo "Nothing to install in $PWD." >&2
        exit 1
    fi
fi

# a language that is neither installed nor among the zips is downloaded, before Kodi is stopped;
# English comes with Kodi
if [ -n "$lang" ] && [ "$lang" != resource.language.en_gb ] && [ -z "$(zip_of "$lang")" ] && [ ! -f "$ADDONS/$lang/addon.xml" ]; then
    langdir=$(mktemp -d)
    trap 'rm -rf "$langdir"' EXIT
    echo "Downloading $lang..."
    zip=$(download_language "$lang" "$langdir") || { echo "$lang could not be downloaded, nothing was changed." >&2; exit 1; }
    add_zip "$lang" "$zip"
fi

# Estuary comes with Kodi, it is not in the add-on folder
if [ -n "$skin" ] && [ "$skin" != skin.estuary ] && [ -z "$(zip_of "$skin")" ] && [ ! -f "$ADDONS/$skin/addon.xml" ]; then
    echo "$skin is neither installed nor among the zips, nothing was changed." >&2
    exit 1
fi

stop_kodi
mkdir -p "$ADDONS"
for ((i = 0; i < ${#ids[@]}; i++)); do
    install_addon "${ids[$i]}" "${files[$i]}"
done
enable_addons "${ids[@]}"
[ -z "$lang" ] || [ "$lang" = resource.language.en_gb ] || enable_addons "$lang"
if [ -n "$skin" ]; then
    set_setting lookandfeel.skin "$skin"
    echo "Kodi starts with $skin"
fi
if [ -n "$lang" ]; then
    set_setting locale.language "$lang"
    case $lang in
        resource.language.ja_*|resource.language.zh_*|resource.language.ko_*)
            font=$(nightcity_fontset "$lang")
            [ -n "$font" ] || font=Arial ;;
        *)
            font=$(get_setting lookandfeel.font)
            case $font in "Nightcity all languages "*) ;; *) font=Default ;; esac ;;
    esac
    set_setting lookandfeel.font "$font"
    echo "Kodi starts in ${lang#resource.language.}, fonts $font"
    tmdbhelper_language "${lang#resource.language.}"
fi

if [ -n "$MAC" ]; then
    exec open -a "$KODI_APP"
fi
exec flatpak run "$APP"
