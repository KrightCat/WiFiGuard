"""Conservative device identity matching; no driver or connection changes."""
import hashlib
import json
import os
from pathlib import Path
import winreg

BASE = r'SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}'


def identity(guid):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, BASE + '\\{' + guid.strip('{}') + '}\\Connection') as key:
            return str(winreg.QueryValueEx(key, 'PnpInstanceID')[0]).casefold()
    except OSError:
        return ''


def removed(guid):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, BASE + '\\{' + guid.strip('{}') + '}'):
            return False
    except FileNotFoundError:
        return True
    except OSError:
        return False


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def bindings(adapters):
    return [{'guid': a.guid, 'name': a.name, 'device_id': identity(a.guid)} for a in adapters]


def save_bindings(path, records):
    try:
        old = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = []
    for row in records:
        aliases = {row['name'].casefold(), row['guid'].casefold()}
        for prior in old:
            if row['device_id'] and prior.get('device_id') == row['device_id']:
                aliases.update(prior.get('aliases', []))
                aliases.update([prior['name'].casefold(), prior['guid'].casefold()])
        row['aliases'] = sorted(aliases)
    write_json(path, records)


def replacement(row, adapters, reserved=()):
    device = row.get('device_id', '')
    if not device or not removed(row['guid']):
        return None
    matches = [a for a in adapters if identity(a.guid) == device]
    if len(matches) == 1 and matches[0].guid not in reserved:
        return matches[0]
    return None


def archive(path):
    payload = path.read_bytes()
    destination = path.parent.parent / 'backups' / ('adapter-recovery-' + hashlib.sha256(payload).hexdigest()[:20] + '.json')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        with destination.open('xb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    if destination.read_bytes() != payload:
        raise RuntimeError('网卡恢复记录备份校验失败，已停止自动处理')
    return destination


def find_role(root, configured, adapters):
    try:
        records = json.loads((Path(root) / 'runtime' / 'adapter-bindings.json').read_text(encoding='utf-8'))
        old = [r for r in records if configured.casefold().strip('{}') in [r['name'].casefold(), r['guid'].casefold(), *r.get('aliases', [])]]
        if len(old) == 1:
            same = [a for a in adapters if a.guid == old[0]['guid'] and old[0].get('device_id') and identity(a.guid) == old[0]['device_id']]
            if len(same) == 1:
                return same[0]
            return replacement(old[0], adapters)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None
