"""Public defaults must work without a specific Wi-Fi card, SSID or game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine import DEFAULTS, load_config
from game_watch import game_running
from network_policy import allowed, choose_roles, connect_candidate, name_pattern, restore_connection
from policy import ModeControl
from route_policy import pause_reason
from winwifi import Native, NetworkUnavailable, _network_rank


def network(ssid, *, protected=False, saved=False, signal=60):
    return dict(ssid=ssid, open=not protected, profile='profile' if saved else '',
                signal=signal, connectable=True)


class PublicDefaults(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'config.json'
        self.cfg = load_config(self.path)
        self.native = Mock()

    def test_fresh_install(self):
        for key in ('trusted_open_ssids', 'protected_hotspot_ssids', 'game_processes',
                    'tunnel_interface', 'tunnel_description', 'primary_interface', 'scout_interface',
                    'ssid_filter'):
            self.assertFalse(self.cfg[key], key)
        self.cfg['trusted_open_ssids'].append('Foo')
        self.assertEqual(load_config(self.path)['trusted_open_ssids'], [])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.cfg['manual_download_enabled'], 0)
        with patch('game_watch._process_api') as api:
            self.assertFalse(game_running())
            api.assert_not_called()

    def test_saved_network_with_any_name(self):
        for name in ['Library', 'Home 2.4 GHz', '办公室', 'Studio[5]', 'Red_6G']:
            for protected in [True, False]:
                self.assertTrue(allowed(network(name, saved=True, protected=protected), self.cfg))
                self.assertFalse(allowed(network(name, protected=protected), self.cfg))
        self.assertFalse(allowed(network('', saved=True), self.cfg))
        self.assertFalse(allowed(dict(network('Known', saved=True), connectable=False), self.cfg))

    def test_pattern_is_never_consent(self):
        cfg = dict(self.cfg, ssid_filter='room[1]-?*')
        self.assertTrue(name_pattern(cfg).fullmatch('Room[1]-A'))
        for other in ['room1-A', 'room[1]-', 'other-room[1]-A']:
            self.assertFalse(name_pattern(cfg).fullmatch(other))
        self.assertFalse(allowed(network('room[1]-A'), cfg))
        self.assertTrue(allowed(network('room[1]-A', saved=True), cfg))
        self.assertFalse(allowed(network('Library', saved=True), cfg))
        with self.assertRaises(ValueError):
            connect_candidate(self.native, 'b', 'Library', cfg)
        self.assertEqual(self.native.mock_calls, [])

    def test_exact_trust_and_manual_selection(self):
        cfg = dict(self.cfg, trusted_open_ssids=['Example'])
        self.assertTrue(allowed(network('Example'), cfg))
        self.assertFalse(allowed(network('example'), cfg))
        self.assertFalse(allowed(network('Example', protected=True), cfg))
        scope = ModeControl('fast', ['Cafe']).snapshot()
        self.assertTrue(allowed(network('Cafe'), cfg, scope))
        self.assertFalse(allowed(network('Example', saved=True), cfg, scope))
        with self.assertRaises(ValueError):
            connect_candidate(self.native, 'a', 'Example', cfg, scope)
        connect_candidate(self.native, 'a', 'Cafe', cfg, scope)
        self.native.connect_open.assert_called_once_with('a', 'Cafe')
        self.assertFalse(allowed(network('Cafe'), cfg, ModeControl('stable', ['Cafe']).snapshot()))
        self.assertFalse(allowed(network('Cafe'), cfg, ModeControl('quick', ['Cafe']).snapshot()))

    def test_protected_hotspot_beats_saved_and_manual(self):
        cfg = dict(self.cfg, protected_hotspot_ssids=['Mobile'])
        scope = ModeControl('fast', ['Mobile']).snapshot()
        self.assertFalse(allowed(network('Mobile', saved=True), cfg, scope))
        with self.assertRaises(ValueError):
            connect_candidate(self.native, 'a', 'Mobile', cfg, scope)
        self.assertEqual(self.native.mock_calls, [])

    def test_target_card_must_own_its_profile(self):
        card = Native.__new__(Native)
        card.visible_networks = lambda guid: [network('Home', saved=guid == 'scout')]
        card.connect_api = Mock()
        self.assertTrue(allowed(card.visible_networks('scout')[0], self.cfg))
        with self.assertRaises(NetworkUnavailable):
            connect_candidate(card, 'primary', 'Home', self.cfg)
        with self.assertRaises(NetworkUnavailable):
            restore_connection(card, 'primary', 'Home', self.cfg)
        with self.assertRaises(NetworkUnavailable):
            card.connect_saved('scout', 'Home', secure=True)
        card.connect_api.assert_not_called()

    def test_secure_profile_wins_over_open_namesake(self):
        secure = network('Same', saved=True, protected=True, signal=30)
        for saved in (False, True):
            self.assertGreater(_network_rank(secure), _network_rank(network('Same', saved=saved, signal=99)))

    def test_detect_live_card_and_preserve_explicit_names(self):
        inactive = SimpleNamespace(name='Dongle', guid='x', index=2, state=4, ipv4='')
        live = SimpleNamespace(name='无线网卡', guid='y', index=11, state=1, ipv4='192.0.2.2')
        roles = choose_roles(self.cfg, [inactive, live])
        self.assertEqual((roles['primary_interface'], roles['scout_interface']), ('无线网卡', 'Dongle'))
        self.assertEqual(choose_roles(roles, [live]), roles)
        single = choose_roles(self.cfg, [live])
        self.assertEqual(single['primary_interface'], '无线网卡')
        self.assertFalse(single['scout_interface'])
        by_id = choose_roles(dict(self.cfg, primary_interface='{X}'), [inactive, live])
        self.assertEqual(by_id['scout_interface'], '无线网卡')
        self.assertEqual(DEFAULTS['primary_interface'], '')

    def test_unknown_tunnel_pauses_by_default(self):
        self.native.best_interface.return_value = 4
        self.native.interface_details.return_value = SimpleNamespace(name='Example',description='Example')
        self.assertTrue(pause_reason(self.native, SimpleNamespace(index=1), SimpleNamespace(index=2), self.cfg))

    def test_reject_bad_settings(self):
        for data in [dict(trusted_open_ssids=['X'], protected_hotspot_ssids=['X']),
                     dict(ssid_filter=['a']), dict(game_processes=['folder/game.exe']),
                     dict(primary_interface='Some', scout_interface='SOME'),
                     dict(trusted_open_ssids=['信'*11]), dict(game_processes=['*.exe'])]:
            self.path.write_text(json.dumps(data), encoding='utf-8')
            with self.subTest(data=data), self.assertRaises(ValueError):
                load_config(self.path)
