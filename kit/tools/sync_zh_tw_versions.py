#!/usr/bin/env python3
"""Synchronize and preview the explicitly curated zh-TW STORE components."""
import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / 'mgu-repo.json'
ID = re.compile(r'[a-z0-9][a-z0-9_-]*\Z')
VERSION = re.compile(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def version_tuple(version):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError(f'Expected STORE numeric x.y.z version, got {version!r}')
    parts = tuple(map(int, version.split('.')))
    if any(n > 2147483647 for n in parts):
        raise ValueError('Version exceeds conservative numeric limit')
    return parts


def next_release(source, previous, changed):
    current = version_tuple(source)
    if previous is None:
        return source
    old_source = version_tuple(previous['sourceVersion'])
    old_release = version_tuple(previous['version'])
    if current < old_source or old_release < old_source:
        raise ValueError('Upstream downgrade or invalid previous STORE release; review manually')
    if not changed and current == old_source:
        return previous['version']
    candidate = max(current, (old_release[0], old_release[1], old_release[2] + 1))
    result = '.'.join(map(str, candidate))
    version_tuple(result)
    return result


def fingerprint(component):
    # SDK and release metadata are deliberately excluded; neither is a source update.
    # Include tracked and nonignored build inputs so local edits can be published too.
    inputs = [component['path']] + [p for p in component['build']['shared'] if p != 'oap-sdk']
    for name in inputs:
        if not isinstance(name, str) or not name or '\\' in name or ':' in name or Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError(f'Unsafe build input: {name!r}')
    raw = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *inputs], cwd=ROOT)
    digest = hashlib.sha256()
    for name in sorted(set(raw.decode('utf-8').split('\0')) - {''}):
        if name.endswith('/store-zh-TW.json'):
            continue
        path = ROOT / name
        if path.is_symlink():
            raise ValueError(f'Symlink build input needs review: {name}')
        if not path.is_file():
            continue
        data = path.read_bytes()
        # Text line endings differ across Windows and Linux checkouts.
        if b'\0' not in data:
            try:
                data.decode('utf-8')
            except UnicodeDecodeError:
                pass
            else:
                data = data.replace(b'\r\n', b'\n')
        digest.update(name.encode('utf-8') + b'\0' + hashlib.sha256(data).digest())
    return digest.hexdigest()


def release_manifest(app, component, previous, signature, force=False):
    source = app['version']
    version_tuple(source)
    if previous is not None:
        if previous.get('id') != app['id'] or previous.get('version') != component.get('version'):
            raise ValueError(f"{app['id']}: previous release and STORE manifest disagree")
        if not re.fullmatch(r'[0-9a-f]{64}', previous.get('inputSha256', '')):
            raise ValueError('Invalid previous release fingerprint')
        version = next_release(source, previous, force or signature != previous['inputSha256'])
    else:
        # Migration: preserve the already published numeric version.
        version = '.'.join(map(str, max(version_tuple(source), version_tuple(component['version']))))
        if force:
            a, b, c = version_tuple(version)
            version = f'{a}.{b}.{c+1}'
            version_tuple(version)
    out = {k: copy.deepcopy(app[k]) for k in ('id', 'title', 'description', 'texts', 'mguHmi', 'requires') if k in app}
    out.update(version=version, sourceVersion=source, inputSha256=signature)
    return out


def release_self_test():
    a = {'id':'redline','version':'2.1.18','title':'Redline'}
    c = {'version':'2.1.18'}
    initial = release_manifest(a, c, None, 'a'*64)
    assert initial['version'] == '2.1.18'
    assert release_manifest(a, c, initial, 'a'*64) == initial
    local = release_manifest(a, c, initial, 'b'*64)
    assert local['version'] == '2.1.19' and local['sourceVersion'] == '2.1.18'
    c['version'] = local['version']
    a['version'] = '2.1.19'
    upstream = release_manifest(a, c, local, 'c'*64)
    assert upstream['version'] == '2.1.20'
    c['version'] = upstream['version']
    a['version'] = '2.2.0'
    assert release_manifest(a, c, upstream, 'd'*64)['version'] == '2.2.0'
    for bad in ('2.1.18-zh.tw.1', '2.1.18.1', '02.1.1'):
        try: version_tuple(bad)
        except ValueError: pass
        else: raise AssertionError('Accepted invalid STORE version')
    a['version'] = '2.1.18'
    try: release_manifest(a, c, upstream, 'e'*64)
    except ValueError: pass
    else: raise AssertionError('Accepted upstream downgrade')
    print('PASS: numeric STORE version, initial migration, local revision, upstream collision, idempotence and downgrade guard')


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
        c['manifest'] = 'store-zh-TW.json'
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
        return a['version']
    updated = synchronize(repo, app, version)
    assert len(updated['components']) == 4 and updated['components'][2]['version'] == '2.1.0'
    assert updated['components'][2]['build']['output'] == 'dist/fourth_app@2.1.0.tgz'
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
    parser.add_argument('--bump', action='append', default=[], metavar='APP_ID')
    args = parser.parse_args()
    if args.bump and not args.write:
        parser.error('--bump requires --write')
    if args.self_test:
        self_test()
        release_self_test()
        return
    repo = load(MANIFEST)
    read_app = lambda i: load(ROOT/'apps'/i/'app.json')
    # Validate the component configuration before accessing its build paths.
    validated = synchronize(repo, read_app, lambda a: a['version'])
    ids = {c['id'] for c in validated['components']}
    if set(args.bump) - ids:
        raise ValueError('Unknown --bump component: ' + repr(set(args.bump) - ids))
    versions, pending = {}, {}
    for c in repo['components']:
        i = c['id']
        app = read_app(i)
        path = ROOT / 'apps' / i / 'store-zh-TW.json'
        previous = load(path) if path.exists() else None
        if previous is None and c.get('manifest') == 'store-zh-TW.json':
            raise ValueError(f'{i}: published release descriptor missing; do not recreate silently')
        record = release_manifest(app, c, previous, fingerprint(c), i in args.bump)
        versions[i] = record['version']
        if record != previous:
            pending[path] = record
        print(f"{i}: upstream {app['version']}; STORE {record['version']}", flush=True)
    updated = synchronize(repo, read_app, lambda a: versions[a['id']])
    if pending and not args.write:
        raise SystemExit('UPDATE REQUIRED: release metadata changed; run with --write')
    for before, after in zip(repo['components'], updated['components']):
        print(f"{after['id']}: {before['version']} -> {after['version']}", flush=True)
    if updated != repo or pending:
        if not args.write:
            raise SystemExit('UPDATE REQUIRED: Run with --write')
        for path, record in pending.items():
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        MANIFEST.write_text(json.dumps(updated, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        print('PASS: Manifest updated')
    else:
        print(f"PASS: All {len(updated['components'])} component versions are synchronized", flush=True)
    if args.preview:
        ids = [c['id'] for c in updated['components']]
        subprocess.run([sys.executable, str(ROOT/'kit/tools/build.py'), *ids, '--language', 'zh-TW', '--preview-only'], cwd=ROOT, check=True)
        verify_preview(updated, lambda i: load(ROOT/'dist'/i/'source/package.json'))
        if 'dtc_scanner' in ids:
            # HEAD is the pre-merge development commit in sync-zh-tw.yml.
            subprocess.run([sys.executable, str(ROOT/'kit/tools/audit_zh_tw_dtc.py'),
                            '--preview'], cwd=ROOT, check=True)
        print(f'PASS: All {len(ids)} curated preview packages match STORE metadata')


if __name__ == '__main__':
    main()
