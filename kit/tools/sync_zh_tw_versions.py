#!/usr/bin/env python3
"""Synchronize and preview the explicitly curated zh-TW STORE components."""
import argparse
import copy
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'mgu-repo.json'
ID = re.compile(r'[a-z0-9][a-z0-9_-]*\Z')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def localized_version(app):
    # Use the builder's real policy, including the legacy three plain versions.
    # Never invent a different version in the STORE manifest.
    from localize import localize_spec
    return localize_spec(app, 'zh-TW')['version']


def synchronize(repo, read_app, version_for):
    updated = copy.deepcopy(repo)
    if updated.get('schema') != 1 or 'apps' in updated or 'tools' in updated:
        raise ValueError('Expected an explicit STORE schema 1 component list')
    components = updated.get('components')
    if not isinstance(components, list) or not components:
        raise ValueError('STORE component list must not be empty')
    seen = set()
    for c in components:
        app_id = c.get('id')
        if not isinstance(app_id, str) or not ID.fullmatch(app_id) or app_id in seen:
            raise ValueError(f'Invalid or duplicate component ID: {app_id!r}')
        seen.add(app_id)
        if c.get('kind') != 'app' or c.get('path') != 'apps/' + app_id or 'ID7' not in c.get('mguHmi', []):
            raise ValueError(f'{app_id}: expected a curated ID7 app and matching path')
        b = c.get('build', {})
        if b.get('python') != 'kit/tools/build.py' or b.get('args') != ['{id}', '--language', 'zh-TW'] or b.get('sdk') != 'oap-sdk':
            raise ValueError(f'{app_id}: unsupported zh-TW build configuration')
        shared = b.get('shared', [])
        if not isinstance(shared, list) or not {'kit/runtime', 'kit/platform', 'kit/localization', 'kit/tools/build.py', 'kit/tools/pack_data.py', 'kit/tools/localize.py', 'kit/tools/locale-revisions.json', 'kit/tools/oapgen', 'oap-sdk'}.issubset(shared):
            raise ValueError(f'{app_id}: missing required build inputs')
        if app_id == 'dtc_scanner' and 'kit/tools/build_diagnostic_tw.py' not in shared:
            raise ValueError('Missing Traditional Chinese diagnostic builder')
        app = read_app(app_id)
        if app.get('id') != app_id:
            raise ValueError(f'{app_id}: app.json ID mismatch')
        version = version_for(app)
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            raise ValueError(f'{app_id}: invalid localized version {version!r}')
        requires = app.get('requires', {})
        if not isinstance(requires, dict):
            raise ValueError(f'{app_id}: invalid dependencies')
        c['version'] = version
        c['requires'] = requires
        b['output'] = f'dist/{app_id}@{version}.tgz'
    return updated


def verify_preview(repo, read_package):
    for c in repo['components']:
        app_id = c['id']
        pkg = read_package(app_id)
        if (pkg.get('name'), pkg.get('version')) != (app_id, c['version']):
            raise ValueError(f'{app_id}: preview package and STORE metadata disagree')


def self_test():
    shared = ['kit/runtime','kit/platform','kit/localization','kit/tools/build.py','kit/tools/pack_data.py','kit/tools/localize.py','kit/tools/locale-revisions.json','kit/tools/oapgen','oap-sdk']
    def component(i):
        return {'id': i, 'kind': 'app', 'path': 'apps/' + i, 'mguHmi': ['ID7'], 'title': 'Custom title', 'version': '1.0.0', 'build': {'python':'kit/tools/build.py','args':['{id}','--language','zh-TW'],'sdk':'oap-sdk','shared':shared[:], 'output': 'old'}}
    repo = {'schema':1,'components':[component(i) for i in ('redline','car_vitals','fourth_app','fifth_app')]}
    def app(i):
        return {'id':i,'version':'2.1.0','requires':{'render':'1.0.0'}}
    def version(a):
        return a['version'] if a['id'] in ('redline','car_vitals') else a['version']+'-zh.tw.1'
    updated = synchronize(repo, app, version)
    assert len(updated['components']) == 4 and updated['components'][2]['version'] == '2.1.0-zh.tw.1'
    assert updated['components'][2]['build']['output'] == 'dist/fourth_app@2.1.0-zh.tw.1.tgz'
    assert updated['components'][0]['title'] == 'Custom title' and repo['components'][0]['version'] == '1.0.0'
    assert synchronize(updated, app, version) == updated
    by_id = {c['id']: {'name':c['id'],'version':c['version']} for c in updated['components']}
    verify_preview(updated, by_id.__getitem__)
    for bad in ('duplicate','wrong-language','wrong-path','wrong-kind','missing-shared'):
        x = copy.deepcopy(repo)
        c = x['components'][0]
        if bad == 'duplicate': x['components'].append(copy.deepcopy(c))
        elif bad == 'wrong-language': c['build']['args'] = ['{id}']
        elif bad == 'wrong-path': c['path'] = '../outside'
        elif bad == 'wrong-kind': c['kind'] = 'tool'
        elif bad == 'missing-shared': c['build']['shared'] = []
        try: synchronize(x, app, version)
        except ValueError: pass
        else: raise AssertionError('Accepted unsafe component: ' + bad)
    try: verify_preview(updated, lambda i: {'name':i,'version':'0.0.0'})
    except ValueError: pass
    else: raise AssertionError('Accepted wrong preview version')
    print('PASS: dynamic fourth/fifth apps, localized versions, idempotence, manifest and preview guards (fixtures)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--preview', action='store_true')
    mode.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    repo = load(MANIFEST)
    updated = synchronize(repo, lambda i: load(ROOT/'apps'/i/'app.json'), localized_version)
    for before, after in zip(repo['components'], updated['components']):
        print(f"{after['id']}: {before['version']} -> {after['version']}", flush=True)
    if updated != repo:
        if not args.write:
            raise SystemExit('UPDATE REQUIRED: Run with --write')
        MANIFEST.write_text(json.dumps(updated, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        print('PASS: Manifest updated')
    else:
        print(f"PASS: All {len(updated['components'])} component versions are synchronized", flush=True)
    if args.preview:
        ids = [c['id'] for c in updated['components']]
        subprocess.run([sys.executable, str(ROOT/'kit/tools/build.py'), *ids, '--language', 'zh-TW', '--preview-only'], cwd=ROOT, check=True)
        verify_preview(updated, lambda i: load(ROOT/'dist'/i/'source/package.json'))
        print(f'PASS: All {len(ids)} curated preview packages match STORE metadata')


if __name__ == '__main__':
    main()
