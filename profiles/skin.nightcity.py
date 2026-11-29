"""kodi-dev profile for Nightcity: the skin settings a pool worker starts with.

A worker starts with the skin settings its template was made with, and those are whatever the
person who made it had set (home rows, a section dropped since). worker() writes them anew: every
setting of the skin, at its default (empty, false) apart from the one-off settings a skin that ran
once has done, and the tour and the news off (the e2e tests switch them on for themselves).

Every setting is listed, not only the ones set: Kodi adds a setting missing from settings.xml
when the skin first uses it, and in that first Kodi session the skin behaves otherwise. On a
worker whose file lacked nc.libview.*, test_library_list failed 8 tests on its first run and
passed on every run after (Kodi had written them all by then); with the two settings in the
file, empty, it passed on the first run too. Settings of other add-ons in the file
(TMDb Helper's) stay as they are.

seed() leaves the default environment's skin settings alone: they are the developer's own.
"""
import os
import re
from xml.sax.saxutils import escape, unescape

ADDON_ID = 'skin.nightcity'
SLOTS = 12
SLOT_KEYS = {'home': ('', '.keep', '.label', '.limit', '.opt', '.order', '.path', '.sort', '.style'),
             'movies': ('', '.keep', '.label', '.opt', '.path', '.style'),
             'shows': ('', '.keep', '.label', '.opt', '.path', '.style')}
STRINGS = ('nc.libdetails.movies', 'nc.libdetails.tvshows', 'nc.libview.movies', 'nc.libview.tvshows',
           'nc.look.tintart', 'nc.movies.interval', 'nc.movies.spotlight', 'nc.news.seen',
           'nc.osd.hide.from', 'nc.osd.hide.secs', 'nc.osd.hide.to', 'nc.osd.hide.wait',
           'nc.shows.interval', 'nc.shows.spotlight', 'nc.sort', 'spotlightinterval', 'spotlightsource')
BOOLS = ('glowoff', 'nc.homekey.off', 'nc.menu.hide.home', 'nc.menu.hide.movies', 'nc.menu.hide.music',
         'nc.menu.hide.search', 'nc.menu.hide.shows', 'nc.osd.autohide.off', 'nc.osd.plot.off', 'nc.osd.stats',
         'nc.ratings.hide.imdb', 'nc.ratings.hide.rt', 'nc.ratings.library', 'nc.ratings.show.lb',
         'nc.ratings.show.mc', 'nc.ratings.show.mdb', 'nc.ratings.show.rtu', 'nc.ratings.show.tmdb',
         'nc.ratings.show.trakt', 'nc.ratings.spotlight', 'nc.ratings.titleonly', 'nc.search.forget',
         'nc.sortdesc')
# done once by the skin's startup (scripts/nightcity.py startup()), the tour and the news
SET = {'nc.migrated': 'true', 'nc.migrated.unwatched': 'true', 'nc.selectaction.done': 'true',
       'nc.chapterthumbs.done': 'true', 'nc.news.off': 'true', 'nc.onboard': 'done'}
SETTING = re.compile(r'<setting id="([^"]+)" type="(bool|string)">([^<]*)</setting>')


def defaults():
    """{id: (type, value)} of every Nightcity setting at its default"""
    values = {name: ('string', '') for name in STRINGS}
    values.update((name, ('bool', 'false')) for name in BOOLS)
    for page, keys in SLOT_KEYS.items():
        for n in range(1, SLOTS + 1):
            values.update(('nc.{}.slot{}{}'.format(page, n, key), ('string', '')) for key in keys)
    for name, value in SET.items():
        values[name] = ('bool' if value == 'true' else 'string', value)
    return values


def settings_xml(text):
    """The settings file TEXT with Nightcity's settings at their defaults, others kept"""
    values = {name: (kind, unescape(value)) for name, kind, value in SETTING.findall(text)
              if not name.startswith('nc.') and name.lower() not in ('glowoff', 'spotlightinterval', 'spotlightsource')}
    values.update(defaults())
    lines = ['    <setting id="{}" type="{}">{}</setting>'.format(name, kind, escape(value))
             for name, (kind, value) in sorted(values.items())]
    return '<settings>\n' + '\n'.join(lines) + '\n</settings>\n'


def seed(kdev, seed_data, args):
    pass


def worker(kdev, seed_data):
    path = os.path.join(kdev.KODI_HOME, 'userdata', 'addon_data', ADDON_ID, 'settings.xml')
    text = open(path, encoding='utf-8').read() if os.path.exists(path) else ''
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(settings_xml(text))
    print('kdev: {} skin settings at their defaults'.format(ADDON_ID))
