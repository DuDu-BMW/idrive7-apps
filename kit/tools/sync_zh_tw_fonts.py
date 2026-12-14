#!/usr/bin/env python3
"""Refresh existing Traditional Chinese atlases only when required glyphs are absent."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'kit/tools'
FONTS = ROOT / 'kit/localization/fonts'


def missing_glyphs(data, chars):
    if data.get('family') != 'cjk' or data.get('source') != 'Noto Sans TC (OFL-1.1)' or not data.get('cacheKey'):
        raise ValueError('Unexpected Traditional Chinese atlas identity')
    sizes = data['sizes']
    if len(sizes) != 1:
        raise ValueError('Unexpected atlas sizes')
    atlas = sizes[0]
    if atlas['atlasW'] != 1024 or not 0 < atlas['atlasH'] <= 2048:
        raise ValueError('Atlas exceeds the supported GPU budget')
    return sorted(ch for ch in set(chars) if ord(ch) > 127 and str(ord(ch)) not in atlas['glyphs'])


def ensure_atlas(path, chars, diagnostic, write, bake):
    def check():
        return missing_glyphs(json.loads(path.read_text(encoding='utf-8')), chars)
    missing = check()
    if not missing:
        print('PASS:', path.name, 'all required glyphs present; unchanged')
        return
    print('MISSING:', path.name, len(missing), repr(''.join(missing[:30])), flush=True)
    if not write:
        raise SystemExit('UPDATE REQUIRED: run with --write')
    previous = path.read_bytes()
    try:
        bake(diagnostic)
        remaining = check()
        if remaining:
            raise ValueError('Missing glyphs after rebuilding ' + path.name + ': ' + repr(''.join(remaining)))
    except BaseException:
        path.write_bytes(previous)
        raise
    print('PASS:', path.name, 'rebuilt and validated')


def bake(diagnostic):
    cmd = [sys.executable, str(TOOLS / 'bake_cjk.py'), '--language', 'zh-TW']
    if diagnostic:
        cmd.append('--diagnostic')
    subprocess.run(cmd, cwd=ROOT, check=True)


def self_test():
    import tempfile
    from unittest.mock import Mock
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'atlas.json'
        def fixture(chars, height=1000):
            p.write_text(json.dumps({'family':'cjk','source':'Noto Sans TC (OFL-1.1)', 'cacheKey':'test', 'sizes':[{'atlasW':1024,'atlasH':height,'glyphs':{str(ord(c)):[] for c in chars}}]}), encoding='utf-8')
        fixture('繁體')
        old = p.read_bytes()
        spy = Mock()
        ensure_atlas(p, '繁體', False, True, spy)
        spy.assert_not_called()
        assert p.read_bytes() == old
        try:
            ensure_atlas(p, '繁體字', False, False, spy)
        except SystemExit:
            pass
        else:
            raise AssertionError('Missing glyph accepted')
        spy.assert_not_called()
        spy = Mock(side_effect=lambda diagnostic: fixture('繁體字'))
        ensure_atlas(p, '繁體字', True, True, spy)
        spy.assert_called_once_with(True)
        fixture('繁體')
        previous = p.read_bytes()
        failed_bake = Mock(side_effect=lambda diagnostic: fixture('繁體'))
        try:
            ensure_atlas(p, '繁體字', True, True, failed_bake)
        except ValueError:
            assert p.read_bytes() == previous
        else:
            raise AssertionError('Incomplete rebuild accepted')
        fixture('繁體字', 2049)
        try:
            ensure_atlas(p, '繁體字', True, True, spy)
        except ValueError:
            pass
        else:
            raise AssertionError('Oversized atlas accepted')
    print('PASS: unchanged atlas, missing-glyph guard, conditional rebuild, GPU budget guard (fixtures)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    from build_diagnostic_tw import catalog
    ui = json.loads((ROOT/'kit/runtime/locales/zh-TW.json').read_text(encoding='utf-8'))
    credit = (ROOT/'kit/localization/credit.zh-TW.json').read_text(encoding='utf-8')
    ui_chars = ''.join(ui.values()) + credit
    diag_chars = ui_chars + ''.join(catalog().values())
    ensure_atlas(FONTS/'cjk-zh-TW.json', ui_chars, False, args.write, bake)
    ensure_atlas(FONTS/'diagnostic-zh-TW.json', diag_chars, True, args.write, bake)


if __name__ == '__main__':
    main()
