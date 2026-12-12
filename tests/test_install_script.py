"""tools/install-kodi-addons.sh against a fake Flatpak home and a fake Mac home: stubs of flatpak,
uname, open and osascript, made-up add-on zips, an add-on database with Kodi's table. No network
and no Kodi: python3 -m unittest discover tests. INSTALL_TEST_BASH=/path/bash runs the script with
another bash (3.2, as macOS has it)."""
import os
import pathlib
import plistlib
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

BASH = os.environ.get('INSTALL_TEST_BASH', 'bash')

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools' / 'install-kodi-addons.sh'
FLATPAK = """#!/bin/sh
case "$1" in
    run) echo "STARTED $2" ;;
    info) echo "     Version: 21.3" ;;
esac
exit 0
"""


def make_zip(folder, addon_id, version):
    path = folder / '{}-{}.zip'.format(addon_id, version)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('{}/addon.xml'.format(addon_id), '<addon id="{}" version="{}"/>'.format(addon_id, version))
    return path


class InstallScript(unittest.TestCase):
    """The Flatpak Kodi of Linux."""
    started = 'STARTED tv.kodi.Kodi'

    def data_folder(self):
        return self.home / '.var' / 'app' / 'tv.kodi.Kodi' / 'data'

    def stubs(self):
        self.stub('flatpak', FLATPAK)

    def stub(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.home, self.cwd, self.bin = base / 'home', base / 'zips', base / 'bin'
        self.data = self.data_folder()
        for folder in (self.cwd, self.bin, self.data / 'addons', self.data / 'userdata' / 'Database'):
            folder.mkdir(parents=True)
        self.stubs()
        self.db = self.data / 'userdata' / 'Database' / 'Addons33.db'
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE installed (id INTEGER PRIMARY KEY, addonID TEXT UNIQUE, enabled BOOLEAN, '
                    'installDate TEXT, lastUpdated TEXT, lastUsed TEXT, origin TEXT NOT NULL DEFAULT "", '
                    'disabledReason INTEGER NOT NULL DEFAULT 0)')
        con.execute("INSERT INTO installed(addonID, enabled, installDate, disabledReason) VALUES('skin.confuse', 0, 'x', 1)")
        con.commit()
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args):
        env = dict(os.environ, HOME=str(self.home), PATH='{}:{}'.format(self.bin, os.environ['PATH']))
        return subprocess.run([BASH, str(SCRIPT), *args], cwd=self.cwd, env=env, capture_output=True, text=True)

    def setting(self, key):
        path = self.data / 'userdata' / 'guisettings.xml'
        if not path.exists():
            return None
        return next((s.text for s in ET.parse(path).getroot().iter('setting') if s.get('id') == key), None)

    def enabled(self):
        con = sqlite3.connect(self.db)
        try:
            return dict(con.execute('SELECT addonID, enabled FROM installed'))
        finally:
            con.close()

    def version(self, addon_id):
        return ET.parse(self.data / 'addons' / addon_id / 'addon.xml').getroot().get('version')

    def test_without_arguments_the_newest_zip_of_each_default_addon(self):
        make_zip(self.cwd, 'skin.nightcity', '0.1')
        make_zip(self.cwd, 'skin.nightcity', '0.2')
        make_zip(self.cwd, 'skin.confuse', '1.0')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version('skin.nightcity'), '0.2')
        self.assertIn(self.started, result.stdout)
        self.assertEqual(self.enabled(), {'skin.confuse': 1, 'skin.nightcity': 1})

    def test_without_arguments_every_plugin_and_skin_its_newest_zip(self):
        # the version decides, not the modification time: a release copied later than a newer beta
        old = make_zip(self.cwd, 'plugin.video.jellycon', '1:1.0.2-5')
        new = make_zip(self.cwd, 'plugin.video.jellycon', '1:1.0.2-6~beta1')
        os.utime(old, (3000, 3000))
        os.utime(new, (2000, 2000))
        beta = make_zip(self.cwd, 'skin.nightcity', '0.4.93~beta4')
        make_zip(self.cwd, 'skin.nightcity', '0.4.93')
        os.utime(beta, (9000, 9000))
        # the id comes from the zip, not its name
        renamed = self.cwd / 'plugin.video.jellycon+py3.zip'
        make_zip(self.cwd, 'plugin.video.jellycon', 'renamed').rename(renamed)
        os.utime(renamed, (500, 500))
        make_zip(self.cwd, 'plugin.video.themoviedb.helper', '1:6.20.2-1')
        make_zip(self.cwd, 'script.module.other', '1.0')
        (self.cwd / 'plugin.broken.zip').write_text('not a zip')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version('plugin.video.jellycon'), '1:1.0.2-6~beta1')
        self.assertEqual(self.version('skin.nightcity'), '0.4.93')
        self.assertEqual(sorted(p.name for p in (self.data / 'addons').iterdir()),
                         ['plugin.video.jellycon', 'plugin.video.themoviedb.helper', 'skin.nightcity'])
        self.assertIn('plugin.broken.zip', result.stderr)

    def test_versions_compare_as_kodi_does(self):
        # epoch first, then ~ below the release, revisions numerically
        for older, newer in (('3.12.6', '1:3.12.6-1~beta1'), ('1:2.2.0-11~beta4', '1:2.2.0-11'),
                             ('1:2.2.0-9', '1:2.2.0-10'), ('0.4.9', '0.4.10'), ('6.22.6-1', '6.22.6-2')):
            for zip in self.cwd.glob('*.zip'):
                zip.unlink()
            a = make_zip(self.cwd, 'plugin.video.x', older)
            b = make_zip(self.cwd, 'plugin.video.x', newer)
            os.utime(a, (2000, 2000))
            os.utime(b, (1000, 1000))
            result = self.run_script()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.version('plugin.video.x'), newer, older)

    def test_without_zips_here_nothing_changes(self):
        make_zip(self.cwd, 'script.module.other', '1.0')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('STARTED', result.stdout)

    def test_zips_given_install_only_those(self):
        make_zip(self.cwd, 'skin.nightcity', '0.1')
        given = make_zip(self.cwd, 'script.other', '2.0')
        result = self.run_script(given.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in (self.data / 'addons').iterdir()), ['script.other'])

    def test_a_prefix_takes_its_newest_zip_as_without_arguments(self):
        older = make_zip(self.cwd, 'skin.nightcity', '0.2~beta5')
        newest = make_zip(self.cwd, 'skin.nightcity', '0.2')
        os.utime(newest, (1000, 1000))  # the highest version counts, not the latest file
        make_zip(self.cwd, 'plugin.video.jellybear', '0.3.1')
        make_zip(self.cwd, 'script.other', '2.0')
        result = self.run_script('skin.night', str(self.cwd / 'plugin.video.jelly'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(newest.name, result.stdout)
        self.assertNotIn(older.name, result.stdout)
        self.assertEqual(self.version('skin.nightcity'), '0.2')
        self.assertEqual(sorted(p.name for p in (self.data / 'addons').iterdir()),
                         ['plugin.video.jellybear', 'skin.nightcity'])

    def test_a_prefix_of_several_addons_changes_nothing(self):
        make_zip(self.cwd, 'skin.nightcity', '0.2')
        make_zip(self.cwd, 'skin.confuse', '1.0')
        result = self.run_script('skin.')
        self.assertEqual(result.returncode, 1)
        self.assertIn('several add-ons (skin.confuse skin.nightcity)', result.stderr)
        self.assertNotIn('STARTED', result.stdout)
        self.assertFalse((self.data / 'addons' / 'skin.nightcity').exists())

    def test_a_prefix_may_name_plexkodiconnect(self):
        make_zip(self.cwd, 'plugin.video.plexkodiconnect', '3.0')
        result = self.run_script('plugin.video.plex')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.data / 'addons' / 'plugin.video.plexkodiconnect').is_dir())

    def test_skin_and_a_language_beyond_the_skin_fonts(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        (self.data / 'addons' / 'resource.language.ja_jp').mkdir()
        (self.data / 'addons' / 'resource.language.ja_jp' / 'addon.xml').write_text('<addon/>')
        result = self.run_script('--skin', 'confuse', '--lang', 'ja')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('lookandfeel.skin'), 'skin.confuse')
        self.assertEqual(self.setting('locale.language'), 'resource.language.ja_jp')
        self.assertEqual(self.setting('lookandfeel.font'), 'Arial')
        self.assertEqual(self.enabled()['resource.language.ja_jp'], 1)

    def test_font_zips_are_installed_by_default(self):
        make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        make_zip(self.cwd, 'resource.font.nightcity.jp', '0.1.1')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in (self.data / 'addons').iterdir()),
                         ['resource.font.nightcity.jp', 'skin.nightcity'])

    def test_a_cjk_language_takes_nightcity_fonts_of_its_region(self):
        make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        make_zip(self.cwd, 'resource.font.nightcity.tc', '0.1.1')
        for code in ('zh_tw', 'ja'):
            folder = self.data / 'addons' / 'resource.language.{}'.format('ja_jp' if code == 'ja' else code)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'addon.xml').write_text('<addon/>')
        result = self.run_script('--skin', 'nightcity', '--lang', 'zh_tw')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('lookandfeel.font'), 'Nightcity all languages TC')
        # Japanese without the jp add-on: Arial
        result = self.run_script('--lang', 'ja')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('lookandfeel.font'), 'Arial')

    def test_a_latin_language_keeps_nightcity_fonts_for_all_languages(self):
        make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        make_zip(self.cwd, 'resource.font.nightcity.sc', '0.1.1')
        (self.data / 'addons' / 'resource.language.zh_cn').mkdir(parents=True)
        (self.data / 'addons' / 'resource.language.zh_cn' / 'addon.xml').write_text('<addon/>')
        self.assertEqual(self.run_script('--lang', 'zh').returncode, 0)
        self.assertEqual(self.setting('lookandfeel.font'), 'Nightcity all languages SC')
        lang = make_zip(self.cwd, 'resource.language.de_de', '11.0')
        result = self.run_script(lang.name, '--lang', 'de')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('lookandfeel.font'), 'Nightcity all languages SC')

    def test_a_latin_language_takes_the_default_fonts(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        lang = make_zip(self.cwd, 'resource.language.de_de', '11.0')
        result = self.run_script('skin.confuse-1.0.zip', lang.name, '--lang=de_DE')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('locale.language'), 'resource.language.de_de')
        self.assertEqual(self.setting('lookandfeel.font'), 'Default')

    def test_english_comes_with_kodi(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        result = self.run_script('--lang', 'en')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.setting('locale.language'), 'resource.language.en_gb')

    def fake_tmdbhelper(self, settings=None):
        """TMDb Helper's language table as the add-on has it: a copy of its consts.py, or a short
        stand-in when the checkout is not at hand."""
        real = ROOT.parent / 'plugin-video-themoviedb-helper' / 'resources' / 'tmdbhelper' / 'lib' / 'addon' / 'consts.py'
        folder = self.data / 'addons' / 'plugin.video.themoviedb.helper' / 'resources' / 'tmdbhelper' / 'lib' / 'addon'
        folder.mkdir(parents=True)
        (folder / 'consts.py').write_text(real.read_text() if real.exists() else
                                          "X = 1\n\nLANGUAGES = (\n    'de-AT', 'de-DE', 'en-US', 'ja-JP',\n    'pt-BR')\n")
        if settings:
            path = self.data / 'userdata' / 'addon_data' / 'plugin.video.themoviedb.helper' / 'settings.xml'
            path.parent.mkdir(parents=True)
            path.write_text(settings)

    def tmdbhelper_language(self):
        """The language TMDb Helper looks up in, by its index into LANGUAGES."""
        import ast
        import re
        consts = (self.data / 'addons' / 'plugin.video.themoviedb.helper' / 'resources' / 'tmdbhelper' / 'lib' / 'addon' / 'consts.py').read_text()
        languages = ast.literal_eval(re.search(r'^LANGUAGES = (\([^)]*\))', consts, re.M).group(1))
        root = ET.parse(self.data / 'userdata' / 'addon_data' / 'plugin.video.themoviedb.helper' / 'settings.xml').getroot()
        setting = next(s for s in root.iter('setting') if s.get('id') == 'language')
        self.assertIsNone(setting.get('default'))
        return languages[int(setting.text)]

    def test_tmdbhelper_looks_up_in_the_language(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        self.fake_tmdbhelper('<settings version="2">\n    <setting id="language" default="true">18</setting>\n'
                             '    <setting id="mpaa_prefix">FSK</setting>\n</settings>\n')
        (self.data / 'addons' / 'resource.language.de_de').mkdir()
        (self.data / 'addons' / 'resource.language.de_de' / 'addon.xml').write_text('<addon/>')
        result = self.run_script('--lang', 'de')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.tmdbhelper_language(), 'de-DE')
        root = ET.parse(self.data / 'userdata' / 'addon_data' / 'plugin.video.themoviedb.helper' / 'settings.xml').getroot()
        self.assertEqual(next(s.text for s in root.iter('setting') if s.get('id') == 'mpaa_prefix'), 'FSK')

    def test_tmdbhelper_english_is_tmdbs_own(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        self.fake_tmdbhelper()
        result = self.run_script('--lang', 'en')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.tmdbhelper_language(), 'en-US')

    def test_without_tmdbhelper_its_settings_stay_away(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        result = self.run_script('--lang', 'en')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.data / 'userdata' / 'addon_data').exists())

    def test_an_unchanged_addon_stays_untouched(self):
        zip_path = make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        self.assertEqual(self.run_script().returncode, 0)
        addon_xml = self.data / 'addons' / 'skin.nightcity' / 'addon.xml'
        cache = self.data / 'addons' / 'skin.nightcity' / '__pycache__'
        cache.mkdir()
        (cache / 'x.cpython-311.pyc').write_bytes(b'cache')
        os.utime(addon_xml, (1, 1))
        db_before = self.db.stat().st_mtime_ns
        guisettings = self.data / 'userdata' / 'guisettings.xml'
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skin.nightcity is up to date', result.stdout)
        self.assertEqual(addon_xml.stat().st_mtime, 1)
        self.assertTrue((cache / 'x.cpython-311.pyc').exists())
        self.assertEqual(self.db.stat().st_mtime_ns, db_before)
        self.assertFalse(guisettings.exists())
        self.assertIn(self.started, result.stdout)

    def test_a_changed_zip_of_the_same_version_is_installed(self):
        zip_path = make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        self.assertEqual(self.run_script().returncode, 0)
        with zipfile.ZipFile(zip_path, 'a') as z:
            z.writestr('skin.nightcity/new.xml', '<new/>')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Installed', result.stdout)
        self.assertTrue((self.data / 'addons' / 'skin.nightcity' / 'new.xml').exists())

    def test_a_file_the_zip_lacks_makes_it_install_again(self):
        make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        self.assertEqual(self.run_script().returncode, 0)
        stray = self.data / 'addons' / 'skin.nightcity' / 'old.xml'
        stray.write_text('<old/>')
        result = self.run_script()
        self.assertIn('Installed', result.stdout)
        self.assertFalse(stray.exists())

    def test_a_setting_already_so_is_not_written(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        self.assertEqual(self.run_script('--skin', 'confuse').returncode, 0)
        guisettings = self.data / 'userdata' / 'guisettings.xml'
        os.utime(guisettings, (1, 1))
        result = self.run_script('--skin', 'confuse')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(guisettings.stat().st_mtime, 1)

    def test_plexkodiconnect_only_when_its_zip_is_given(self):
        make_zip(self.cwd, 'skin.nightcity', '0.4.110')
        pkc = make_zip(self.cwd, 'plugin.video.plexkodiconnect', '3.12.6')
        make_zip(self.cwd, 'plugin.video.plexkodiconnect.movies', '3.0')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in (self.data / 'addons').iterdir()), ['skin.nightcity'])
        self.assertIn('PlexKodiConnect only when its zip is given', result.stderr)
        result = self.run_script(pkc.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.data / 'addons' / 'plugin.video.plexkodiconnect').is_dir())

    def test_refusals_change_nothing(self):
        make_zip(self.cwd, 'skin.confuse', '1.0')
        for args in (['--lang', 'xyz1'], ['--skin', 'unknown'], ['missing.zip'], ['missing'], ['--skin']):
            result = self.run_script(*args)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn('nothing was changed', result.stderr, args)
            self.assertNotIn('STARTED', result.stdout, args)
        self.assertFalse((self.data / 'addons' / 'skin.confuse').exists())
        self.assertIsNone(self.setting('lookandfeel.skin'))


class MacInstallScript(InstallScript):
    """Kodi.app of a Mac: its data in ~/Library/Application Support/Kodi, started with open -a."""

    def data_folder(self):
        return self.home / 'Library' / 'Application Support' / 'Kodi'

    def stubs(self):
        self.app = self.home / 'Applications' / 'Kodi.app'
        (self.app / 'Contents').mkdir(parents=True)
        with open(self.app / 'Contents' / 'Info.plist', 'wb') as f:
            plistlib.dump({'CFBundleShortVersionString': '21.2.0'}, f)
        self.started = 'STARTED -a {}'.format(self.app)
        self.stub('uname', '#!/bin/sh\necho Darwin\n')
        self.stub('open', '#!/bin/sh\necho "STARTED $*"\n')
        self.stub('osascript', '#!/bin/sh\nexit 0\n')
        self.stub('pgrep', '#!/bin/sh\nexit 1\n')  # no Kodi runs

    def test_kodi_app_in_the_home_applications(self):
        make_zip(self.cwd, 'skin.nightcity', '0.1')
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('STARTED -a {}'.format(self.app), result.stdout)

    def test_without_kodi_app_nothing_changes(self):
        make_zip(self.cwd, 'skin.nightcity', '0.1')
        shutil.rmtree(self.app)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('No Kodi.app', result.stderr)
        self.assertFalse((self.data / 'addons' / 'skin.nightcity').exists())

    def test_help_with_bsd_tools(self):
        result = self.run_script('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Kodi.app on a Mac', result.stdout)
        self.assertNotIn('set -euo', result.stdout)


if __name__ == '__main__':
    unittest.main()
