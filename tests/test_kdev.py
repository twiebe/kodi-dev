"""Unit tests for kdev's pure helpers: python3 -m unittest discover tests"""
import importlib.machinery
import importlib.util
import os
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
loader = importlib.machinery.SourceFileLoader('kdev', os.path.join(ROOT, 'kdev'))
spec = importlib.util.spec_from_loader('kdev', loader)
kdev = importlib.util.module_from_spec(spec)
loader.exec_module(kdev)


class PoolName(unittest.TestCase):
    def test_default_pool(self):
        for value in (None, '', '1'):  # KDEV_POOL=1: "on the pool", as the skin's tests set it
            self.assertEqual(kdev.pool_name(value), 'pool')

    def test_named_pool(self):
        self.assertEqual(kdev.pool_name('e2e'), 'e2e')

    def test_a_name_must_make_valid_instance_names(self):
        for value in ('E2E', 'a b', '-x', 'x' * 29):
            with self.assertRaises(SystemExit):
                kdev.pool_name(value)


class PoolLock(unittest.TestCase):
    def test_free_without_a_lock_file(self):
        with mock.patch.object(kdev, 'INSTANCES', '/nonexistent'):
            self.assertEqual(kdev.pool_in_use(), '')

    def test_held_while_a_run_has_the_flock(self):
        import fcntl
        import tempfile
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kdev, 'INSTANCES', folder):
            os.makedirs(os.path.join(folder, kdev.POOL))
            path = kdev.pool_lock_file()
            with open(path, 'w') as held:
                held.write('pid 42 since 01:00')
                held.flush()
                fcntl.flock(held, fcntl.LOCK_EX)
                self.assertEqual(kdev.pool_in_use(), 'pid 42 since 01:00')
                with self.assertRaises(SystemExit):
                    kdev.pool_free_or_die('up')
            self.assertEqual(kdev.pool_in_use(), '')


class PoolSize(unittest.TestCase):
    def size(self, available, cores=14, **kw):
        return kdev.pool_size(available, cores, **kw)[0]

    def test_memory_bound(self):
        # 5.5 GB available: (5.5 - 1.5 reserve) / 1.0 per worker (Kodi, Jellyfin, fault proxy) = 4
        self.assertEqual(self.size(5.5), 4)

    def test_cores_bound(self):
        self.assertEqual(self.size(20, cores=6), 3)

    def test_maximum(self):
        self.assertEqual(self.size(64, cores=64), 8)

    def test_at_least_one(self):
        self.assertEqual(self.size(0.5), 1)
        self.assertEqual(self.size(4, cores=1), 1)

    def test_running_pool_counts_as_available(self):
        # A running pool already took its memory: 2.5 GB left + 3 workers
        self.assertEqual(self.size(2.5, running=3), 4)

    def test_explains_the_calculation(self):
        n, text = kdev.pool_size(5.5, 14)
        for part in ('5.5', '1.5', '1.0', '= 4', '7', '8', 'N = 4'):
            self.assertIn(part, text)


class WorkerCompose(unittest.TestCase):
    def test_default_setup_needs_no_file(self):
        self.assertIsNone(kdev.worker_compose([]))

    def test_mounts_the_addons_in_kodi_only(self):
        text = kdev.worker_compose(['/w/skin:/home/kodi/.kodi/addons/skin.x'])
        self.assertIn('  kodi:\n    volumes:\n      - /w/skin:/home/kodi/.kodi/addons/skin.x\n', text)
        # every worker has its own Jellyfin: no shared network, no service switched off
        for word in ('networks', 'profiles', 'jellyfin'):
            self.assertNotIn(word, text)

    def test_cpus_limit_the_kodi(self):
        text = kdev.worker_compose(['/a:/home/kodi/.kodi/addons/a'], cpus=1.5)
        self.assertIn('    cpus: 1.5\n    volumes:', text)
        self.assertIn('    cpus: 2\n', kdev.worker_compose([], cpus=2))
        self.assertIsNone(kdev.worker_compose([], cpus=None))


class Restart(unittest.TestCase):
    """The entrypoint starts a new Kodi as soon as the old one quits: restart waits for the
    old process only and never kills the new one."""

    def restart(self, pids):
        calls = []
        with mock.patch.object(kdev, 'compose', return_value='kodi\n'), \
                mock.patch.object(kdev, 'kodi_pids', side_effect=pids), \
                mock.patch.object(kdev, 'kodi_exec', side_effect=lambda *a, **k: calls.append(a)), \
                mock.patch.object(kdev, 'rpc'), mock.patch.object(kdev, 'wait_for'), \
                mock.patch.object(kdev.time, 'sleep'), mock.patch('builtins.print'):
            kdev.cmd_restart(None)
        return [c for c in calls if c[0] in ('kill', 'pkill')]

    def test_new_kodi_up_at_once_is_left_alone(self):
        self.assertEqual(self.restart([{'100'}, {'200'}]), [])

    def test_old_kodi_that_hangs_is_killed(self):
        hanging = [{'100'}] * 200
        self.assertEqual(self.restart(hanging), [('kill', '-KILL', '100')])


class FreeSlot(unittest.TestCase):
    def test_first_unused(self):
        self.assertEqual(kdev.free_slot({1, 2}, set()), 3)

    def test_skips_slot_with_a_port_in_use(self):
        # Slot 1 is free here, but another checkout's instance holds its Jellyfin port
        self.assertEqual(kdev.free_slot(set(), {8106}), 2)
        self.assertEqual(kdev.free_slot(set(), {5901}), 2)

    def test_slot_ports(self):
        self.assertEqual(kdev.slot_ports(2), {'JELLYFIN_PORT': 8116, 'FAULTPROXY_PORT': 8117,
                                              'KODI_RPC_PORT': 8100, 'KODI_VNC_PORT': 5902})


class DockerPorts(unittest.TestCase):
    def test_parses_published_host_ports(self):
        lines = ['127.0.0.1:8117->8096/tcp', '', '127.0.0.1:5901->5900/tcp, 127.0.0.1:8090->8080/tcp',
                 '0.0.0.0:9000->9000/tcp, :::9000->9000/tcp', '8096/tcp']
        self.assertEqual(kdev.parse_docker_ports(lines), {8117, 5901, 8090, 9000})



class Builtin(unittest.TestCase):
    """A builtin goes to Kodi as a builtin to execute, not as a button action: Kodi drops actions
    while the topmost modal dialog plays its close animation."""

    def run_builtin(self, command):
        calls = []
        with mock.patch.object(kdev, 'kodi_exec', side_effect=lambda *a, **k: calls.append(a)):
            kdev.cmd_builtin(mock.Mock(command=command))
        return calls

    def test_sends_an_execbuiltin_packet(self):
        (call,) = self.run_builtin('SetFocus(9109)')
        self.assertNotIn('kodi-send', call)
        self.assertEqual(call[:2], ('python3', '-c'))
        self.assertIn('ACTION_EXECBUILTIN', call[2])
        self.assertEqual(call[3:], ('SetFocus(9109)',))


class MusicLibrary(unittest.TestCase):
    """The seeded music: what the skins' music tests need (several albums for a home row, an
    artist with two albums, albums with several tracks), each track tagged and with a cover."""

    def test_albums_for_a_home_row_and_an_artist_with_two(self):
        albums = [(artist, album) for artist, _, _, albums in kdev.MUSIC for album, _, _ in albums]
        self.assertGreaterEqual(len(albums), 7)
        self.assertTrue(any(len(albums) > 1 for _, _, _, albums in kdev.MUSIC))
        self.assertTrue(any(len(tracks) >= 5 for _, _, _, albums in kdev.MUSIC for _, _, tracks in albums))

    def test_tracks_are_tagged_in_folders_by_artist_and_album(self):
        tracks = kdev.music_tracks()
        first = tracks[0]
        self.assertEqual(first['path'], 'Neon Drift/Afterglow Avenue/01 - Midnight Grid.mp3')
        self.assertEqual(first['tags'], {'title': 'Midnight Grid', 'artist': 'Neon Drift',
                                         'album_artist': 'Neon Drift', 'album': 'Afterglow Avenue',
                                         'track': '1/5', 'date': '2019', 'genre': 'Synthwave'})
        self.assertEqual(len({t['path'] for t in tracks}), len(tracks))
        self.assertEqual(len({t['frequency'] for t in tracks}), len(tracks))  # a tone of its own

    def test_cover_per_album_and_pictures_per_artist(self):
        images = {i['path']: i for i in kdev.music_images()}
        for artist, _, _, albums in kdev.MUSIC:
            self.assertIn(artist + '/folder.jpg', images)
            self.assertIn(artist + '/backdrop.jpg', images)
            for album, _, _ in albums:
                self.assertEqual(images['{}/{}/cover.jpg'.format(artist, album)]['text'], album)

    def test_commands_only_for_missing_files(self):
        tracks, images = kdev.music_tracks(), kdev.music_images()
        done = {'music/' + t['path'] for t in tracks[1:]} | {'music/' + i['path'] for i in images[1:]}
        commands = kdev.music_commands('/out', lambda rel: rel in done)
        self.assertEqual(len(commands), 2)
        track, image = commands
        self.assertEqual(track[-1], '/out/music/' + tracks[0]['path'])
        self.assertIn('album=Afterglow Avenue', track)
        self.assertIn('track=1/5', track)
        self.assertIn(str(kdev.MUSIC_SECONDS), ' '.join(track))
        self.assertEqual(image[-1], '/out/music/' + images[0]['path'])
        self.assertIn('-frames:v', image)


class Extras(unittest.TestCase):
    """kdev seed --extras: the default pool's template data, written again from nfo files."""

    def test_sets(self):
        self.assertEqual(kdev.parse_extras(None), ())
        self.assertEqual(kdev.parse_extras(''), ('pool',))
        self.assertEqual(kdev.parse_extras('pool,mixed'), ('pool', 'mixed'))
        with self.assertRaises(SystemExit):
            kdev.parse_extras('bulk')

    def test_pool_set_as_the_tests_read_it(self):
        files = kdev.extra_media(('pool',))
        movies = [rel for rel in files if rel.startswith('bulk/') and rel.endswith('.mkv')]
        self.assertEqual(len(movies), 1000)
        self.assertEqual(movies[0], 'bulk/Bulk 0000 (1950)/Bulk 0000 (1950).mkv')
        self.assertIn('bulk/Bulk 0999 (1969)/Bulk 0999 (1969).mkv', files)
        bulk = files['bulk/Bulk 0031 (1981)/Bulk 0031 (1981).nfo']
        for part in ('<genre>Drama</genre><genre>G11</genre>', '<studio>Studio 1</studio>', '<tag>T1</tag>'):
            self.assertIn(part, bulk)
        self.assertEqual(bulk.count('<actor>'), 5)
        episodes = [rel for rel in files if rel.startswith('bulkshows/') and rel.endswith('.mkv')]
        self.assertEqual(len(episodes), 800)
        self.assertIn('<uniqueid type="tmdb">603</uniqueid>', files['movies/The Matrix (1999)/The Matrix (1999).nfo'])
        self.assertIn('<uniqueid type="tvdb">81189</uniqueid>', files['shows/Breaking Bad/tvshow.nfo'])
        self.assertIs(files['shows/Breaking Bad/Season 01/Breaking Bad S01E03.mkv'], kdev.LINK)

    def test_actors_wrap_around(self):
        self.assertIn('<name>Actor 399</name><role>Role 1</role><', kdev.actors(398))
        self.assertIn('<name>Actor 0</name><role>Role 2</role>', kdev.actors(398))

    def test_mixed_set_without_nfo(self):
        files = kdev.extra_media(('mixed',))
        self.assertFalse(any(rel.endswith('.nfo') for rel in files))
        self.assertEqual(files['mixed/DVD Demo/VIDEO_TS/VIDEO_TS.IFO'], '')
        self.assertIs(files['home/sub/Party.mkv'], kdev.LINK)
        self.assertEqual(kdev.extra_dirs(('pool',)), [])

    def test_writes_once_and_links_the_clip(self):
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as data, mock.patch.object(kdev, 'DATA', data):
            clip = os.path.join(data, 'media', kdev.EXTRA_CLIP)
            os.makedirs(os.path.dirname(clip))
            with open(clip, 'w') as f:
                f.write('clip')
            for written in (15, 0):
                with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                    kdev.seed_extra_media(('mixed',))
                self.assertIn(' {} files written'.format(written), out.getvalue())
            self.assertEqual(os.stat(os.path.join(data, 'media', 'home', 'Beach.mkv')).st_ino, os.stat(clip).st_ino)
            self.assertTrue(os.path.isdir(os.path.join(data, 'media', 'mixed', 'BD Demo', 'BDMV', 'PLAYLIST')))


class JellyfinProfile(unittest.TestCase):
    """profiles/plugin.video.jellyfin.py: no first start dialogs, kdev syncs the libraries."""

    profile = kdev.load_profile('plugin.video.jellyfin')

    def test_libraries_to_sync_skips_synced_ones(self):
        sync = {'Whitelist': ['m1', 'Mixed:x2'], 'Libraries': []}
        libraries = {'Movies': 'm1', 'Mixed': 'x2', 'Music': 'u3', 'Shows': 's4'}
        self.assertEqual(self.profile.libraries_to_sync(sync, libraries), ['u3', 's4'])

    def test_nothing_synced_yet(self):
        self.assertEqual(self.profile.libraries_to_sync({}, {'Music': 'u3'}), ['u3'])

    def test_mixed_and_home_stay_out_of_kodis_library(self):
        libraries = {'Bulk': 'b1', 'Mixed': 'x2', 'Home': 'h3'}
        self.assertEqual(self.profile.libraries_to_sync({}, libraries, kdev.KODI_NO_SYNC), ['b1'])

    def test_one_sync_for_all_libraries(self):
        # Kodi splits builtin parameters at commas: the id list goes URL encoded
        self.assertEqual(self.profile.sync_command(['u3', 's4']),
                         'RunPlugin(plugin://plugin.video.jellyfin/?mode=synclib&id=u3%2Cs4)')

    def test_sync_done_once_whitelisted_and_nothing_left(self):
        done = self.profile.sync_done
        self.assertTrue(done({'Whitelist': ['u3', 's4'], 'Libraries': []}, ['u3', 's4']))
        self.assertFalse(done({'Whitelist': ['u3', 's4'], 'Libraries': ['s4']}, ['u3', 's4']))
        self.assertFalse(done({'Whitelist': ['u3'], 'Libraries': []}, ['u3', 's4']))


class Plex(unittest.TestCase):
    """KDEV_PLEX=1 adds Plex; without it compose and the seed stay as they were."""

    def compose_args(self, values, *args):
        with mock.patch.object(kdev, 'env', return_value=values), \
                mock.patch.object(kdev, 'pool_workers', return_value=[]), \
                mock.patch.object(kdev.subprocess, 'run') as run:
            run.return_value.returncode = 0
            kdev.compose(*args)
        return run.call_args[0][0]

    def test_off_by_default(self):
        cmd = self.compose_args({}, 'up', '-d', '--build')
        self.assertNotIn('--profile', cmd)

    def test_on_with_kdev_plex(self):
        cmd = self.compose_args({'KDEV_PLEX': '1'}, 'up', '-d')
        self.assertEqual(cmd[cmd.index('--profile') + 1], 'plex')
        self.assertLess(cmd.index('--profile'), cmd.index('up'))

    def test_fault_proxy_in_front_of_plex_only_with_plex(self):
        self.assertNotIn('compose.plex.yaml', self.compose_args({}, 'up', '-d'))
        self.assertIn('compose.plex.yaml', self.compose_args({'KDEV_PLEX': '1'}, 'up', '-d'))

    def test_down_stops_plex_too(self):
        self.assertIn('--profile', self.compose_args({}, 'down'))

    def test_never_on_pool_workers(self):
        with mock.patch.object(kdev, 'INSTANCE', 'pool-0'), \
                mock.patch.object(kdev, 'pool_workers', return_value=['pool-0']), \
                mock.patch.object(kdev, 'env', return_value={'KDEV_PLEX': '1'}):
            self.assertFalse(kdev.plex_enabled())

    def test_port_per_slot(self):
        with mock.patch.object(kdev, 'read_env', side_effect=[{}, {}, {'KDEV_SLOT': '3'}]), \
                mock.patch.object(kdev, 'INSTANCE', 'x'), mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(kdev.env()['PLEX_PORT'], '32430')

    def test_seeded_movies_without_the_year(self):
        media = dict(kdev.plex_base_media())
        self.assertEqual(media['movies/Kdev Alpha (2001)/Kdev Alpha (2001).mkv'], 'movies/Kdev Alpha/Kdev Alpha.mkv')
        self.assertEqual(media['shows/Kdev Show/Season 01/Kdev Show S01E01.mkv'],
                         'shows/Kdev Show/Season 01/Kdev Show S01E01.mkv')

    def test_synthetic_library(self):
        self.assertEqual(kdev.synthetic_movies(2), ['Kdev Movie 00001', 'Kdev Movie 00002'])
        shows = kdev.synthetic_shows(2, 2, 3)
        self.assertEqual(sorted(shows), ['Kdev Series 0001', 'Kdev Series 0002'])
        self.assertEqual(len(shows['Kdev Series 0002']), 6)
        self.assertEqual(shows['Kdev Series 0001'][-1], 'Season 02/Kdev Series 0001 - S02E03.mkv')

    def test_exactly_as_many_as_asked_for(self):
        self.assertEqual(kdev.folders_to_change(['a', 'b', 'c'], ['b', 'c', 'd']), (['d'], ['a']))


class PlexKodiConnectProfile(unittest.TestCase):
    """profiles/plugin.video.plexkodiconnect.py: PKC connected without its setup wizard."""

    profile = kdev.load_profile('plugin.video.plexkodiconnect')
    plex = {'internal': 'http://plex:32400', 'name': 'kdev-plex', 'machine_identifier': 'abc'}

    def test_server_and_setup_done(self):
        values = self.profile.settings(self.plex, 'http://plex:32400')
        self.assertEqual((values['ipaddress'], values['port'], values['https']), ('plex', '32400', 'false'))
        self.assertEqual(values['plex_machineIdentifier'], 'abc')
        # no library choice dialog for this server, no install questions, no plex.tv
        self.assertEqual(values['sections_asked_for_machine_identifier'], 'abc')
        self.assertEqual(values['InstallQuestionsAnswered'], 'true')
        self.assertEqual(values['myplexlogin'], 'false')
        self.assertTrue(values['username'])
        # it would set a password on Kodi's web server
        self.assertEqual(values['enableTextureCache'], 'false')

    def test_through_the_fault_proxy(self):
        plex = dict(self.plex, internal='http://kdev-plex:32400', faultproxy='http://faultproxy:32400')
        kdev_mod = mock.Mock()
        kdev_mod.env.return_value = {}
        self.assertEqual(self.profile.server_url(kdev_mod, plex), 'http://kdev-plex:32400')
        kdev_mod.env.return_value = {'KDEV_PLEX_FAULTPROXY': '1'}
        url = self.profile.server_url(kdev_mod, plex)
        self.assertEqual(self.profile.settings(plex, url)['ipaddress'], 'faultproxy')

    def test_masterlock_sources_once(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring('<sources><video><default pathversion="1"/></video></sources>')
        self.assertTrue(self.profile.add_masterlock_sources(root))
        paths = [p.text for p in root.iter('path')]
        self.assertEqual(sorted(paths), ['nfs://', 'nfs://', 'plugin://', 'plugin://', 'smb://', 'smb://'])
        self.assertFalse(self.profile.add_masterlock_sources(root))

    def test_advanced_setting(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring('<advancedsettings><loglevel>1</loglevel></advancedsettings>')
        self.assertTrue(self.profile.set_advanced(root, 'videolibrary/cleanonupdate', 'false'))
        self.assertEqual(root.find('videolibrary/cleanonupdate').text, 'false')
        self.assertFalse(self.profile.set_advanced(root, 'videolibrary/cleanonupdate', 'false'))

    def test_sync_time_from_the_log(self):
        line = '2026-11-21 16:00:{:06.3f} T:9 info <general>: PLEX.sync: {}'.format
        state = self.profile.sync_state
        self.assertEqual(state([line(1, 'Initial start-up full sync starting')]), (None, None))
        done = state([line(1, 'Initial start-up full sync starting'), line(13.5, 'Initial start-up full sync successful')])
        self.assertEqual(done[0], 'done')
        self.assertAlmostEqual(done[1], 12.5)
        self.assertEqual(state([line(1, 'Doing initial sync on Kodi startup'),
                                line(2, 'Startup sync has not yet been successful')]), ('failed', None))

    def test_only_a_kodi_run_after_the_seed(self):
        start = '2026-11-21 16:00:00.000 T:1 info <general>: Starting Kodi from Debian'
        lines = [start, 'x']
        at = self.profile.log_time(start)
        self.assertEqual(self.profile.run_after(lines, at - 5), lines)
        self.assertEqual(self.profile.run_after(lines, at + 5), [])

    def test_repository_zip(self):
        index = ('<addons><addon id="metadata.themoviedb.org.python" version="3.2.2"><extension '
                 'point="xbmc.addon.metadata"><path>metadata.themoviedb.org.python/m-3.2.2.zip</path>'
                 '</extension></addon></addons>')
        self.assertEqual(self.profile.repo_zip(index, 'metadata.themoviedb.org.python'),
                         ('3.2.2', 'metadata.themoviedb.org.python/m-3.2.2.zip'))


class KodiBuild(unittest.TestCase):
    """KDEV_KODI picks the Kodi image: 21 from Debian by default, 22 built from its git tag."""

    def test_default_is_debians_21(self):
        build = kdev.kodi_build({})
        self.assertEqual(build['KODI_DOCKERFILE'], 'Dockerfile')
        self.assertEqual(build['KODI_IMAGE'], 'kodi-dev/kodi:trixie')

    def test_debian_suite_names_the_21_image(self):
        self.assertEqual(kdev.kodi_build({'KODI_DEBIAN_SUITE': 'forky'})['KODI_IMAGE'], 'kodi-dev/kodi:forky')

    def test_22_from_source_with_its_own_image(self):
        build = kdev.kodi_build({'KDEV_KODI': '22'})
        self.assertEqual(build['KODI_DOCKERFILE'], 'Dockerfile.source')
        self.assertEqual(build['KODI_IMAGE'], 'kodi-dev/kodi:' + build['KODI_REF'])

    def test_own_values_win(self):
        build = kdev.kodi_build({'KDEV_KODI': '22', 'KODI_REF': 'master', 'KODI_IMAGE': 'x:y'})
        self.assertEqual((build['KODI_REF'], build['KODI_IMAGE']), ('master', 'x:y'))
        self.assertEqual(kdev.kodi_build({'KDEV_KODI': '22', 'KODI_REF': 'master'})['KODI_IMAGE'],
                         'kodi-dev/kodi:master')

    def test_unknown_version(self):
        with self.assertRaises(SystemExit):
            kdev.kodi_build({'KDEV_KODI': '19'})


class PoolKodi(unittest.TestCase):
    """A pool keeps the Kodi its template was made for."""

    def pool(self, folder, version=None):
        data = os.path.join(folder, 'k22', 'data')
        os.makedirs(data)
        open(os.path.join(data, 'seed.json'), 'w').close()
        if version:
            with open(os.path.join(data, 'kodi.version'), 'w') as f:
                f.write(version + '\n')

    def test_new_pool_takes_the_request_or_the_default(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kdev, 'INSTANCES', folder), \
                mock.patch.object(kdev, 'POOL', 'k22'):
            self.assertEqual(kdev.pool_kodi('22'), '22')
            self.assertEqual(kdev.pool_kodi(None), '21')

    def test_existing_pool_keeps_its_version(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kdev, 'INSTANCES', folder), \
                mock.patch.object(kdev, 'POOL', 'k22'):
            self.pool(folder, '22')
            self.assertEqual(kdev.pool_kodi(None), '22')
            self.assertEqual(kdev.pool_kodi('22'), '22')
            with self.assertRaises(SystemExit):
                kdev.pool_kodi('21')

    def test_pool_from_before_kdev_kodi_is_21(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kdev, 'INSTANCES', folder), \
                mock.patch.object(kdev, 'POOL', 'k22'):
            self.pool(folder)
            self.assertEqual(kdev.pool_kodi(None), '21')
            with self.assertRaises(SystemExit):
                kdev.pool_kodi('22')

    def test_worker_env_pins_the_version_over_the_process(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(kdev, 'INSTANCES', folder), \
                mock.patch.object(kdev, 'ROOT', folder), mock.patch.object(kdev, 'INSTANCE', 'k22-0'), \
                mock.patch.dict(os.environ, {'KDEV_KODI': '21'}):
            os.makedirs(os.path.join(folder, 'k22-0'))
            with open(os.path.join(folder, 'k22-0', '.env'), 'w') as f:
                f.write('ADDON_ID=skin.x\n')
            kdev.pool_worker_kodi('k22-0', '22')
            text = open(os.path.join(folder, 'k22-0', '.env')).read()
            self.assertIn('ADDON_ID=skin.x', text)
            self.assertEqual(text.count('KDEV_KODI='), 1)
            self.assertEqual(kdev.env()['KODI_DOCKERFILE'], 'Dockerfile.source')

if __name__ == '__main__':
    unittest.main()


class FaultproxyHostTest(unittest.TestCase):
    def test_host_and_origin_are_the_upstreams(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'faultproxy', os.path.join(os.path.dirname(__file__), '..', 'faultproxy', 'faultproxy.py'))
        proxy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proxy)
        headers = proxy.set_host(['Host: faultproxy:32400', 'Origin: http://faultproxy:32400', 'Upgrade: websocket'],
                                 'kdev-plex:32400')
        self.assertEqual(headers, ['Upgrade: websocket', 'Host: kdev-plex:32400', 'Origin: http://kdev-plex:32400'])
        self.assertEqual(proxy.set_host(['Host: faultproxy:32400'], 'kdev-plex:32400'), ['Host: kdev-plex:32400'])


class SeedProblems(unittest.TestCase):
    CURRENT = {'admin': {'token': 't', 'api_key': 'k'}, 'users': {'tester': {}},
               'libraries': {'Movies': '1', 'Shows': '2', 'Music': '3'},
               'items': {'Kdev Alpha': 'a', 'Blue Satellite': 'b'}}

    def test_a_current_seed_has_none(self):
        self.assertEqual(kdev.seed_problems(self.CURRENT), [])

    def test_an_old_seed_lacks_the_libraries_and_the_music(self):
        old = dict(self.CURRENT, items={'Kdev Alpha': 'a'})
        del old['libraries']
        problems = kdev.seed_problems(old)
        self.assertIn('libraries', problems)
        self.assertIn('libraries.Music', problems)
        self.assertIn('items (no music album)', problems)

    def test_check_seed_dies_with_how_to_fix_it(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'seed.json'), 'w') as f:
                json.dump({'admin': {}}, f)
            with mock.patch.object(kdev, 'die', side_effect=SystemExit) as die, self.assertRaises(SystemExit):
                kdev.check_seed(folder, 'run kdev seed')
            self.assertIn('run kdev seed', die.call_args[0][0])
            self.assertIn('libraries', die.call_args[0][0])


class SameSeed(unittest.TestCase):
    def test_a_worker_of_an_older_template_gets_a_new_copy(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            worker, template = os.path.join(folder, 'w.json'), os.path.join(folder, 't.json')
            self.assertFalse(kdev.same_seed(worker, template))
            for path, text in ((worker, '{"a": 1}'), (template, '{"a": 1}')):
                with open(path, 'w') as f:
                    f.write(text)
            self.assertTrue(kdev.same_seed(worker, template))
            with open(template, 'w') as f:
                f.write('{"a": 2}')
            self.assertFalse(kdev.same_seed(worker, template))


class PoolDefaultSource(unittest.TestCase):
    @staticmethod
    def seeded(folder, seed=SeedProblems.CURRENT):
        import json
        os.makedirs(os.path.join(folder, 'instances', 'pool', 'data'))
        with open(os.path.join(folder, 'instances', 'pool', 'data', 'seed.json'), 'w') as f:
            json.dump(seed, f)
        return os.path.join(folder, 'instances', 'pool', 'data')

    def source(self, root, main):
        with mock.patch.object(kdev, 'ROOT', root), mock.patch.object(kdev, 'main_checkout', return_value=main), \
                mock.patch.object(kdev, 'POOL', 'edge'):
            return kdev.pool_default_source()

    def test_a_pool_of_its_own_takes_the_default_pools_template(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            template = self.seeded(folder)
            self.assertEqual(self.source(folder, folder), template)

    def test_a_worktree_takes_the_default_pool_of_the_main_checkout(self):
        import tempfile
        with tempfile.TemporaryDirectory() as main, tempfile.TemporaryDirectory() as worktree:
            template = self.seeded(main)
            self.assertEqual(self.source(worktree, main), template)

    def test_an_old_default_pool_is_passed_over(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.seeded(folder, {'admin': {}})
            self.assertEqual(self.source(folder, folder), os.path.join(folder, 'data'))

    def test_without_a_seeded_default_pool_data(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.source(folder, folder), os.path.join(folder, 'data'))

    def test_the_default_pool_takes_data(self):
        with mock.patch.object(kdev, 'POOL', 'pool'):
            self.assertEqual(kdev.pool_default_source(), os.path.join(kdev.ROOT, 'data'))


class NightcityWorkerSettings(unittest.TestCase):
    """profiles/skin.nightcity.py: a pool worker starts with every skin setting at its default."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('nightcity_profile', os.path.join(ROOT, 'profiles', 'skin.nightcity.py'))
        cls.profile = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.profile)

    def test_old_choices_go_back_to_the_defaults(self):
        text = self.profile.settings_xml('<settings>\n    <setting id="nc.movies.slot3" type="string">unwatched</setting>\n'
                                         '    <setting id="nc.sortdesc" type="bool">true</setting>\n</settings>\n')
        self.assertIn('<setting id="nc.movies.slot3" type="string"></setting>', text)
        self.assertIn('<setting id="nc.sortdesc" type="bool">false</setting>', text)

    def test_every_setting_is_in_the_file_and_the_one_offs_are_done(self):
        text = self.profile.settings_xml('')
        for line in ('<setting id="nc.libview.movies" type="string"></setting>',
                     '<setting id="nc.home.slot12.style" type="string"></setting>',
                     '<setting id="nc.migrated.unwatched" type="bool">true</setting>',
                     '<setting id="nc.onboard" type="string">done</setting>'):
            self.assertIn(line, text)

    def test_other_addons_settings_stay(self):
        text = self.profile.settings_xml('<settings><setting id="TMDbHelper.Service" type="bool">true</setting>'
                                         '<setting id="TMDbHelper.Blur.Size" type="string">a &amp; b</setting></settings>')
        self.assertIn('<setting id="TMDbHelper.Service" type="bool">true</setting>', text)
        self.assertIn('<setting id="TMDbHelper.Blur.Size" type="string">a &amp; b</setting>', text)


class PoolRemove(unittest.TestCase):
    """pool remove deletes the workers; the default pool's template only with --template."""

    def remove(self, pool, template):
        import argparse
        import tempfile
        folder = tempfile.mkdtemp()
        for name in (pool, pool + '-0'):
            os.makedirs(os.path.join(folder, name, 'data'))
            open(os.path.join(folder, name, 'data', 'seed.json'), 'w').close()
        open(os.path.join(folder, pool + '-0', 'ports.env'), 'w').close()
        with mock.patch.object(kdev, 'INSTANCES', folder), mock.patch.object(kdev, 'POOL', pool), \
                mock.patch.object(kdev, 'pool_down'), mock.patch.object(kdev, 'wipe_data'), \
                mock.patch('builtins.print') as printed:
            kdev.pool_remove(argparse.Namespace(yes=True, template=template))
        left = sorted(os.listdir(folder))
        import shutil
        shutil.rmtree(folder)
        return left, ' '.join(str(c) for c in printed.call_args_list)

    def test_the_default_pool_keeps_its_template(self):
        left, output = self.remove('pool', False)
        self.assertEqual(left, ['pool'])
        self.assertIn('--template', output)

    def test_template_deletes_the_default_pools_template_too(self):
        self.assertEqual(self.remove('pool', True)[0], [])

    def test_a_pool_of_its_own_loses_its_template(self):
        self.assertEqual(self.remove('edge', False)[0], [])


class FreshMachine(unittest.TestCase):
    """What stopped a first setup on a new machine (2026-12-12), caught before it costs a run."""

    def test_folders_of_another_owner_are_named(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            mine = os.path.join(folder, 'mine')
            os.makedirs(mine)
            self.assertEqual(kdev.foreign_owned([mine, os.path.join(folder, 'missing')], os.getuid()), [])
            self.assertEqual(kdev.foreign_owned([mine], os.getuid() + 1), [mine])

    def test_an_addon_folder_needs_its_addon_xml(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn('no addon.xml', kdev.addon_dir_problem(folder))
            self.assertIn('build.py', kdev.addon_dir_problem(folder))
            with open(os.path.join(folder, 'addon.xml'), 'w') as f:
                f.write('<addon id="x"/>')
            self.assertEqual(kdev.addon_dir_problem(folder), '')
            self.assertIn('does not exist', kdev.addon_dir_problem(os.path.join(folder, 'nope')))
        self.assertEqual(kdev.addon_dir_problem(''), '')
