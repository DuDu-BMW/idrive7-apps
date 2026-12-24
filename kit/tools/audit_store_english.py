#!/usr/bin/env python3
"""Read-only audit of curated STORE app display strings. No network or repo writes."""
import argparse
import csv
import json
import os
import subprocess
import re
import tempfile
from collections import defaultdict, Counter
from pathlib import Path

LATIN = re.compile(r'[A-Za-z]')
HAN = re.compile(r'[\u3400-\u9fff\uf900-\ufaff]')
# Deliberately narrow: direct quoted literals only. Dynamic strings and other
# drawing calls are NOT exhaustively extracted by this audit.
CALL = re.compile(r'(?<![\w$.])(?:translateUI|t|cv\.text|cv\.textWidth)\s*\(\s*([\'\"])((?:\\.|(?!\1)[^\\\r\n])*)\1')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def static_labels(app):
    yield 'title', app.get('title')
    for i, screen in enumerate(app.get('screens', [])):
        yield f'screens[{i}].title', screen.get('title')
        for j, button in enumerate(screen.get('buttons', [])):
            if len(button) > 1:
                yield f'screens[{i}].buttons[{j}]', button[1]
        for j, item in enumerate(screen.get('items', [])):
            if len(item) > 2:
                yield f'screens[{i}].items[{j}]', item[2]
    for i, setting in enumerate(app.get('settings', [])):
        yield f'settings[{i}].label', setting.get('label')
        for j, opt in enumerate(setting.get('options', [])):
            if len(opt) > 1:
                yield f'settings[{i}].options[{j}]', opt[1]


def js_labels(source):
    # Skip obvious standalone comments. This is a candidate scanner, not a JS parser.
    in_comment = False
    for no, line in enumerate(source.splitlines(), 1):
        stripped = line.lstrip()
        if in_comment:
            if '*/' in stripped:
                in_comment = False
            continue
        if stripped.startswith('/*'):
            in_comment = '*/' not in stripped
            continue
        if stripped.startswith('//'):
            continue
        for match in CALL.finditer(line):
            quote, value = match.groups()
            # Do not guess at JavaScript escapes, or concatenate dynamic strings.
            tail = line[match.end():].lstrip()
            if '\\' in value or not tail.startswith((',', ')')):
                continue
            yield no, value


def classify(key, cn, tw, runtime=False):
    if not isinstance(key, str) or not LATIN.search(key) or HAN.search(key):
        return None
    key = key.strip()
    if not key:
        return None
    def lookup(d):
        if key in d:
            return d[key]
        if runtime:
            # Runtime has case-insensitive exact matching, unlike localize_spec.
            folded = {k.lower(): v for k, v in d.items()}
            return folded.get(key.lower())
        return None
    c, t = lookup(cn), lookup(tw)
    if t is not None and HAN.search(t):
        return None
    if t is not None:
        return 'review-existing-non-Han'
    if c is not None and HAN.search(c):
        return 'can-convert-from-zh-CN'
    return 'missing-zh-TW-and-usable-zh-CN'


def audit(root):
    repo = read(root / 'mgu-repo.json')
    cn = read(root / 'kit/runtime/locales/zh-CN.json')
    tw = read(root / 'kit/runtime/locales/zh-TW.json')
    rows = defaultdict(set)
    def add(app, key, where, runtime=False):
        category = classify(key, cn, tw, runtime)
        if category:
            rows[(category, key.strip())].add(f'{app}: {where}')
    for c in repo['components']:
        app = c['id']
        if c.get('kind') != 'app' or c.get('path') != 'apps/' + app or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', app):
            raise ValueError('Unexpected curated app: ' + repr(app))
        folder = root / 'apps' / app
        for where, key in static_labels(read(folder / 'app.json')):
            add(app, key, 'app.json ' + where)
        for path in sorted(folder.rglob('*.js')):
            if any(x in ('node_modules', 'dist', 'dtc_db') for x in path.relative_to(folder).parts):
                continue
            for no, key in js_labels(path.read_text(encoding='utf-8')):
                add(app, key, f'{path.relative_to(folder).as_posix()}:{no}', True)
    return rows


def can_defer(rows, old):
    prior = {key.casefold() for key in old}
    return bool(rows) and all(c == 'missing-zh-TW-and-usable-zh-CN' and key.casefold() not in prior for c,key in rows)


def self_test():
    assert classify('Boost', {'Boost':'增压'}, {'Boost':'渦輪壓力'}) is None
    assert classify('New setting', {'New setting':'新设置'}, {}) == 'can-convert-from-zh-CN'
    assert classify('HUD', {'HUD':'HUD'}, {'HUD':'HUD'}) == 'review-existing-non-Han'
    assert classify('New English', {}, {}) == 'missing-zh-TW-and-usable-zh-CN'
    assert classify('BOOST', {}, {'Boost':'渦輪壓力'}, True) is None
    assert classify('BOOST', {}, {'Boost':'渦輪壓力'}, False) == 'missing-zh-TW-and-usable-zh-CN'
    assert list(js_labels('// t("ignore")\ncv.text("Hello", 0, 0);\nt("a" + n);\ntranslateUI(\'gone\');')) == [(2,'Hello'),(4,'gone')]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        def save(p, obj):
            p = root/p; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(obj), encoding='utf-8')
        save('mgu-repo.json', {'components':[{'id':'demo','kind':'app','path':'apps/demo'}]})
        save('kit/runtime/locales/zh-CN.json', {'Boost':'增压'})
        save('kit/runtime/locales/zh-TW.json', {'Boost':'渦輪壓力'})
        save('apps/demo/app.json', {'title':'Boost','settings':[{'label':'New setting','options':[['x','HUD']]}]})
        (root/'apps/demo/main.js').write_text('cv.text("New setting", 0, 0);', encoding='utf-8')
        rows = audit(root)
        assert len(rows) == 2 and len(rows[('missing-zh-TW-and-usable-zh-CN','New setting')]) == 2
        missing = [('missing-zh-TW-and-usable-zh-CN','New setting')]
        assert can_defer(missing, {})
        assert not can_defer(missing, {'New setting':'old'})
        assert not can_defer(missing + [('review-existing-non-Han','HUD')], {})
        assert not can_defer([('can-convert-from-zh-CN','Boost')], {})
        print('PASS: English fallback and blocking checks')
    print('PASS: static labels, direct JS literals, catalog coverage, case matching, duplicate grouping (fixtures)')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--check', action='store_true', help='fail if unreviewed display candidates remain')
    args = ap.parse_args()
    if args.self_test:
        self_test(); return
    root = Path.cwd()
    rows = audit(root)
    policy = read(root / 'kit/tools/zh_tw_english_review.json')
    keep = set(policy['keepEnglish'])
    rows = {k: v for k, v in rows.items() if k[1] not in keep or k[0] == 'can-convert-from-zh-CN'}
    report = Path(tempfile.gettempdir())/'mgu-zh-TW-english-audit.tsv'
    with report.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter='\t', lineterminator='\n')
        writer.writerow(['category','English','locations'])
        for (category,key), locations in sorted(rows.items()):
            writer.writerow([category,key,'; '.join(sorted(locations))])
    counts = Counter(category for category,key in rows)
    for category in ('can-convert-from-zh-CN','missing-zh-TW-and-usable-zh-CN','review-existing-non-Han'):
        print(f'{category}: {counts[category]}')
        sample = [key for c,key in sorted(rows) if c == category][:20]
        for key in sample:
            print('  ', repr(key))
    print('Report:', report)
    if args.check and rows and os.getenv('GITHUB_ACTIONS') == 'true' and os.getenv('GITHUB_WORKFLOW') == 'Sync Traditional Chinese Apps':
        old = json.loads(subprocess.check_output(['git','show','HEAD:kit/runtime/locales/zh-TW.json']))
        if can_defer(rows, old):
            print(f'::warning::{len(rows)} UI strings pending zh-TW translation. Keeping English for now.')
            summary = os.getenv('GITHUB_STEP_SUMMARY')
            if summary:
                with open(summary, 'a', encoding='utf-8') as f:
                    print('## ID7 pending translations', file=f)
                    print(file=f)
                    for category, key in sorted(rows):
                        print('    ' + json.dumps(key, ensure_ascii=False), file=f)
            return
    if args.check and rows:
        raise SystemExit('STOP: unreviewed English display candidates; review report before publishing')
    print('PASS: read-only audit; no repository files changed. Candidate scan is not exhaustive.')


if __name__ == '__main__':
    main()
