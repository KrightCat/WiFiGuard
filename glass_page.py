"""Assemble local-only WebView2 assets. No remote resources, URL handlers or local port."""
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parent / 'glass'


def _widget(name, test_script):
    def asset(ext):
        return (ROOT / (name+'.'+ext)).read_text(encoding='utf-8-sig')
    return (asset('html').replace('/*STYLE*/',asset('css'))
            .replace('/*SCRIPT*/',asset('js')+'\n;'+test_script)
            .replace('__NONCE__',secrets.token_hex(20)))


def tray_page(test_script=''):
    return _widget('tray', test_script)


def page(test_script=''):
    def read(name):
        return (ROOT / name).read_text(encoding='utf-8-sig')
    css = '\n'.join(read(key+'.css') for key in ('base','desktop','list','settings','details'))
    scripts = []
    for name in ('common','desktop','sliders','list','settings','window','details','dialogs'):
        source = read(name+'.js')
        if name in ('list','settings','window','details'):
            source = '(()=>{\n'+source+'\n})()'
        scripts.append(source)
    js = '\n;\n'.join(scripts+[test_script])
    return (read('index.html').replace('/*STYLE*/',css).replace('/*SCRIPT*/',js)
            .replace('__NONCE__',secrets.token_hex(20)))


if __name__ == '__main__':
    Path('glass-test.html').write_text(page(),encoding='utf8')
