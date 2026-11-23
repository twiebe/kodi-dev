"""kodi-dev profile for PlexKodiConnect (PKC): connect the add-on to the Plex Media Server of
kodi-dev (KDEV_PLEX=1) without its first start wizard, so it syncs the Plex libraries into
Kodi's library at Kodi start.

seed() writes PKC's settings: server address, name and machineIdentifier, no plex.tv sign-in
(the server lets the Docker networks in without a token), the install questions answered
(add-on paths, no music, nothing from FanArtTV), the libraries as already chosen (all of
them) and a device id (PKC asks for a Kodi restart when it makes one). Kodi's sources.xml and advancedsettings.xml get what PKC's setup would add itself and
then restart Kodi for. Artwork caching stays off: it needs a password on Kodi's web server,
which PKC would set, and kdev's JSON-RPC calls go without one. It also downloads PKC's
helper add-ons (plugin.video.plexkodiconnect.movies/.tvshows, which are not in Kodi's
repository) from PKC's own repository. Other settings and the synced library stay as they
are. kdev runs it while Kodi is stopped.

With KDEV_PLEX_FAULTPROXY=1 PKC goes through the fault proxy (http://faultproxy:32400), so
kdev fault can fail selected Plex requests.

started() runs once Kodi is up again: it waits for PKC's sync at Kodi start and prints how
long it took (from kodi.log) and how many movies and episodes are in Kodi's library.
"""
import glob
import gzip
import io
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

ADDON_ID = 'plugin.video.plexkodiconnect'
HELPERS = {'plugin.video.plexkodiconnect.movies': '3.0.2', 'plugin.video.plexkodiconnect.tvshows': '3.0.2'}
HELPER_URL = 'https://raw.githubusercontent.com/croneter/binary_repo/master/stable_py3/{0}/{0}-{1}.zip'
# Debian's Kodi ships TMDb's movie scraper 1.3.1, PKC wants the API of 3.x (a Kodi from kodi.tv
# updates it from the repository): installed from the official repository next to it
TMDB_SCRAPER = 'metadata.themoviedb.org.python'

# PKC's setup adds these to sources.xml (twice each) and restarts Kodi if one is missing
MASTERLOCK_SOURCES = ('smb://', 'nfs://', 'plugin://')
MASTERLOCK_NAME = 'PlexKodiConnect Masterlock Hack'

# kodi.log lines of PKC's sync thread: the very first sync, and the one at every later start
SYNC_START = ('Initial start-up full sync starting', 'Doing initial sync on Kodi startup')
SYNC_DONE = ('Initial start-up full sync successful', 'Done initial sync on Kodi startup')
SYNC_FAILED = ('Initial start-up full sync unsuccessful', 'Startup sync has not yet been successful')


def server_url(kdev, plex):
    """Plex directly, or through the fault proxy with KDEV_PLEX_FAULTPROXY=1 (kdev fault)."""
    if kdev.env().get('KDEV_PLEX_FAULTPROXY', '').lower() in ('1', 'true', 'yes', 'on'):
        return plex['faultproxy']
    return plex['internal']


def settings(plex, url):
    """PKC settings for the server PLEX (seed data) at URL."""
    address = urllib.parse.urlparse(url)
    return {
        'ipaddress': address.hostname, 'port': str(address.port), 'https': 'false',
        'plex_servername': plex['name'], 'plex_machineIdentifier': plex['machine_identifier'],
        'plex_serverowned': 'true',
        # signed in "with old settings": a user name, no token, no plex.tv
        'username': 'kdev', 'userid': '', 'accessToken': '', 'plex_restricteduser': 'false',
        'myplexlogin': 'false', 'enforceUserLogin': 'false',
        # install questions, the Kodi DB wipe at first start (restarts Kodi), the library choice
        'InstallQuestionsAnswered': 'true', 'kodi_db_has_been_wiped_clean': 'true',
        'sections_asked_for_machine_identifier': plex['machine_identifier'],
        'warned_setting_videoplayer.autoplaynextitem': 'true',
        'useDirectPaths': '0', 'enableMusic': 'false', 'FanartTV': 'false',
        'enableTextureCache': 'false',
    }


def set_setting(text, key, value):
    line = '    <setting id="{}">{}</setting>'.format(key, value)
    pattern = r'[ \t]*<setting id="{}"[^>]*?(/>|>[^<]*</setting>)'.format(re.escape(key))
    if re.search(pattern, text):
        return re.sub(pattern, lambda m: line, text, count=1)
    return text.replace('</settings>', line + '\n</settings>')


def add_masterlock_sources(root):
    """Add PKC's two sources per protocol to the <video> part of sources.xml ROOT; True if changed."""
    video = root.find('video')
    if video is None:
        video = ET.SubElement(root, 'video')
        ET.SubElement(video, 'default', pathversion='1')
    changed = False
    for protocol in MASTERLOCK_SOURCES:
        for _ in range(2 - sum(p.text == protocol for p in video.iter('path'))):
            source = ET.SubElement(video, 'source')
            ET.SubElement(source, 'name').text = MASTERLOCK_NAME
            ET.SubElement(source, 'path', pathversion='1').text = protocol
            ET.SubElement(source, 'allowsharing').text = 'true'
            changed = True
    return changed


def set_advanced(root, path, value):
    """Set ROOT/PATH (e.g. videolibrary/cleanonupdate) of advancedsettings.xml; True if changed."""
    element = root
    for name in path.split('/'):
        element = element.find(name) if element.find(name) is not None else ET.SubElement(element, name)
    if (element.text or '').strip() == value:
        return False
    element.text = value
    return True


def update_xml(path, top, change):
    tree = ET.parse(path) if os.path.exists(path) else ET.ElementTree(ET.Element(top))
    if change(tree.getroot()) or not os.path.exists(path):
        ET.indent(tree, space='    ')
        tree.write(path, encoding='utf-8', xml_declaration=True)


def repo_zip(index, addon_id):
    """(version, zip path in the repository) of ADDON_ID in the repository's addons.xml INDEX."""
    for addon in ET.fromstring(index).findall('addon'):
        if addon.get('id') == addon_id:
            return addon.get('version'), addon.find("extension[@point='xbmc.addon.metadata']/path").text
    return None, None


def download_addon(kdev, addon_id, version, url):
    print('kdev: downloading {} {}'.format(addon_id, version))
    try:
        data = urllib.request.urlopen(url, timeout=60).read()
    except OSError as e:
        print('kdev: could not download {} ({}), PKC will not start without it'.format(url, e))
        return
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(os.path.join(kdev.KODI_HOME, 'addons'))


def install_addons(kdev):
    def installed(addon_id):
        return os.path.exists(os.path.join(kdev.KODI_HOME, 'addons', addon_id, 'addon.xml'))
    for addon_id, version in HELPERS.items():
        if not installed(addon_id):
            download_addon(kdev, addon_id, version, HELPER_URL.format(addon_id, version))
    if not installed(TMDB_SCRAPER):
        # the index kodi/install_deps.py keeps, else the repository's
        cache = os.path.join(kdev.KODI_HOME, 'kodi-dev-cache', 'addons.xml')
        repo = 'https://mirrors.kodi.tv/addons/omega'
        try:
            index = open(cache, 'rb').read() if os.path.exists(cache) else gzip.decompress(
                urllib.request.urlopen(repo + '/addons.xml.gz', timeout=60).read())
        except OSError as e:
            print('kdev: could not read the Kodi repository ({}), PKC needs {} 3.x'.format(e, TMDB_SCRAPER))
            return
        version, path = repo_zip(index, TMDB_SCRAPER)
        download_addon(kdev, TMDB_SCRAPER, version, repo + '/' + path)


def seed(kdev, seed_data, args):
    plex = seed_data.get('plex')
    if not plex:
        print('kdev: no Plex in this environment (KDEV_PLEX=1 in .env, ./kdev up, ./kdev seed), '
              'PlexKodiConnect stays as it is')
        return
    addon_data = os.path.join(kdev.KODI_HOME, 'userdata', 'addon_data', ADDON_ID)
    os.makedirs(addon_data, exist_ok=True)
    settings_path = os.path.join(addon_data, 'settings.xml')
    text = open(settings_path).read() if os.path.exists(settings_path) else '<settings version="2">\n</settings>\n'
    old = re.search(r'<setting id="plex_machineIdentifier"[^>/]*>([^<]*)</setting>', text)
    if old and old.group(1) not in ('', plex['machine_identifier']):
        print('kdev: the Plex server is a new one, PKC keeps the items of the old one until '
              './kdev reset --yes')
    url = server_url(kdev, plex)
    values = settings(plex, url)
    # PKC asks for a Kodi restart when it makes its device id itself
    client_id = re.search(r'<setting id="plex_client_Id"[^>/]*>([^<]+)</setting>', text)
    values['plex_client_Id'] = client_id.group(1) if client_id else str(uuid.uuid4())
    for key, value in values.items():
        text = set_setting(text, key, value)
    with open(settings_path, 'w') as f:
        f.write(text)

    userdata = os.path.join(kdev.KODI_HOME, 'userdata')
    update_xml(os.path.join(userdata, 'sources.xml'), 'sources', add_masterlock_sources)
    # add-on paths: PKC turns library cleaning off
    update_xml(os.path.join(userdata, 'advancedsettings.xml'), 'advancedsettings',
               lambda root: set_advanced(root, 'videolibrary/cleanonupdate', 'false'))
    install_addons(kdev)
    os.makedirs(os.path.dirname(marker_path(kdev)), exist_ok=True)
    with open(marker_path(kdev), 'w') as f:
        f.write(str(time.time()))
    print('kdev: PlexKodiConnect connected to {} ({}) at {}'.format(plex['name'], plex['machine_identifier'], url))


def log_time(line):
    # Kodi in the container logs in UTC
    return datetime.strptime(line[:23], '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo=timezone.utc).timestamp()


def marker_path(kdev):
    """seed() writes the time into it: started() only reads a Kodi run that began later."""
    return os.path.join(kdev.KODI_HOME, 'temp', 'kdev-plexkodiconnect-seeded')


def sync_state(lines):
    """('done', seconds) once PKC's sync at this Kodi start ended, ('failed', None) when it
    failed, else (None, None). LINES: kodi.log of the current Kodi run."""
    start = None
    for line in lines:
        if any(s in line for s in SYNC_START):
            start = log_time(line)
        elif start is not None and any(s in line for s in SYNC_DONE):
            return 'done', log_time(line) - start
        elif start is not None and any(s in line for s in SYNC_FAILED):
            return 'failed', None
    return None, None


def run_after(lines, since):
    """The lines of the last Kodi run in LINES (kodi.log) if it started after SINCE, else []."""
    starts = [i for i, line in enumerate(lines) if 'Starting Kodi' in line]
    if not starts or log_time(lines[starts[-1]]) < since:
        return []
    return lines[starts[-1]:]


def current_run(kdev):
    """kodi.log of the Kodi run started after seed(); right after the start kodi.log can still
    be the one of the run before."""
    lines = open(kdev.KODI_LOG, errors='replace').read().splitlines() if os.path.exists(kdev.KODI_LOG) else []
    try:
        since = float(open(marker_path(kdev)).read())
    except (OSError, ValueError):
        since = 0
    return run_after(lines, since)


def library_counts(kdev):
    """Movies and episodes of PKC in Kodi's newest video database."""
    paths = glob.glob(os.path.join(kdev.KODI_HOME, 'userdata', 'Database', 'MyVideos*.db'))
    db = max(paths, key=lambda p: int(re.search(r'(\d+)\.db$', p).group(1)))
    with sqlite3.connect('file:{}?mode=ro'.format(db), uri=True) as conn:
        def count(view):
            return conn.execute("SELECT COUNT(*) FROM {} WHERE strPath LIKE 'plugin://plugin.video.plexkodiconnect%'"
                                .format(view)).fetchone()[0]
        return count('movie_view'), count('episode_view')


def started(kdev, seed_data, args):
    plex = seed_data.get('plex')
    if not plex:
        return
    print('kdev: waiting for the PlexKodiConnect sync of {} movies and {} episodes'.format(
        plex['movies'], plex['episodes']))
    deadline = time.time() + 600 + (plex['movies'] + plex['episodes']) / 2
    while time.time() < deadline:
        state, seconds = sync_state(current_run(kdev))
        if state == 'done':
            # its last writes can still be in an open transaction
            wanted, until = (plex['movies'], plex['episodes']), time.time() + 120
            while library_counts(kdev) != wanted and time.time() < until:
                time.sleep(1)
            movies, episodes = library_counts(kdev)
            print('kdev: PlexKodiConnect sync done in {:.1f} s, Kodi has {} movies and {} episodes from Plex'.format(
                seconds, movies, episodes))
            return
        if state == 'failed':
            kdev.die('the PlexKodiConnect sync failed, see ./kdev log -g PLEX')
        time.sleep(2)
    kdev.die('timed out waiting for the PlexKodiConnect sync, see ./kdev log -g PLEX')
