"""Synthetic opt-in settings for the simulated adapters in automated tests."""
import json
from pathlib import Path

from engine import DEFAULTS

_IDS = [*range(12), 123, *range(300, 307), 319, 320, 329, *range(400, 408), 415, 418,
        422, 426, 427, 430, 437, 444, 455, 456, 466, 477, 499, *range(500, 508),
        551, 552, 553, 888, 998]
TEST_CONFIG = dict(
    DEFAULTS, manual_download_enabled=1, primary_interface='WLAN 2', scout_interface='WLAN',
    protected_hotspot_ssids=['Demo-Phone'], game_processes=['Arena.exe', 'Rally.exe'],
    ssid_filter='Lab-???-AP', tunnel_interface='DemoTunnel', tunnel_description='Example Adapter',
    trusted_open_ssids=[f'Lab-{i:03d}-AP' for i in _IDS] + ['Lab-416-ap', 'Lab-401-ap'],
)


def seed_config(folder):
    (Path(folder) / 'config.json').write_text(json.dumps(TEST_CONFIG), encoding='utf-8')
