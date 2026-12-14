"""Read-only DTC and UI review for the zh-TW branch, Python 3.12 standard library."""
import argparse
from collections import Counter
import csv
import html
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zlib

import build_diagnostic_tw as builder

ROOT = Path(__file__).resolve().parents[2]
DB = 'apps/dtc_scanner/dtc_db.pack'
OV = 'kit/localization/diagnostic-overrides.zh-TW.json'
UI = 'kit/runtime/locales/zh-TW.json'
FULL = 'kit/localization/diagnostic-full.zh-TW.json'
NUM = re.compile(r'(?<![A-Za-z0-9_])\d+(?:\.\d+)*(?![A-Za-z0-9_])')
HEX = re.compile(r'0x[0-9A-Fa-f]+')
HAN = re.compile('[一-鿿]')
# Paired source and target patterns. These are review hints, never replacements.
RULES = [
    ('bleed', '出血', '依系統確認排氣或洩壓'),
    ('theft|thiefproof', '搶劫', '防盜'),
    ('wake', '醒來', '喚醒'),
    ('band', '樂隊', '核對頻段或生產線語境'),
    ('haptic', '哈斯特', '觸覺回饋'),
    ('answer-back', '目標答案', '核對警示回饋'),
    ('wash', '洗衣', '清洗'),
    ('fan', '粉絲', '核對喇叭或風扇'),
    ('jet|fly', '飛機', '核對噴嘴、引射泵或飛輪'),
    ('lane departure', '車道出發', '車道偏離'),
    ('boost pressure', '出血|提高壓力', '核對渦輪壓力'),
    ('fault memory', '回憶', '故障記憶'),
    ('transmission oil', '輸送石油', '變速箱油'),
]
RULES = [(re.compile(a, re.I), re.compile(b), c) for a, b, c in RULES]


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError('Duplicate JSON key in catalog')
    return obj


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def parts(data):
    if data[:8] != b'MGUPACK1':
        raise ValueError('Invalid database header')
    start = 12 + struct.unpack_from('<I', data, 8)[0]
    index = json.loads(zlib.decompress(data[12:start], -15))
    for name, (off, n) in index['files'].items():
        if off < 0 or n <= 0 or start + off + n > len(data):
            raise ValueError('Invalid database member')
        yield name, data[start + off:start + off + n]


def texts(data):
    result = set()
    def walk(obj):
        if isinstance(obj, str):
            result.add(obj)
        elif isinstance(obj, (dict, list)):
            for child in (obj.values() if isinstance(obj, dict) else obj):
                walk(child)
    for name, raw in parts(data):
        if name.startswith('tables/'):
            walk(json.loads(zlib.decompress(raw, -15)))
    if not result:
        raise ValueError('Empty diagnostic database')
    return result


def unpack(data):
    result = {}
    for name, raw in parts(data):
        if name == 'zh-TW.json' or name.startswith('zh-TW.json#'):
            block = json.loads(zlib.decompress(raw, -15), object_pairs_hook=unique)
            if result.keys() & block.keys():
                raise ValueError('Duplicate packed translation')
            result.update(block)
    return result


def safe(value):
    value = re.sub(r'[\x00-\x1f\x7f]', ' ', value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def audit(base, output, preview=False):
    sha = git('rev-parse', '--verify', '--end-of-options', base+'^{commit}').decode().strip()
    def before(path):
        return git('show', sha+':'+path)
    def current(path):
        return (ROOT/path).read_bytes()
    def read(path, source=current):
        return json.loads(source(path), object_pairs_hook=unique)
    db = current(DB)
    old_db = before(DB)
    keys = texts(db)
    old_keys = keys if db == old_db else texts(old_db)
    ov, prior = read(OV), read(OV, before)
    ui, old_ui = read(UI), read(UI, before)
    full, old_full = read(FULL), read(FULL, before)
    cat = builder.catalog()
    rows = []
    def note(level, kind, key='', value='', hint=''):
        rows.append((level, kind, key, value, hint))
    if preview:
        directory = ROOT/'dist/dtc_scanner/source/javascript'
        if (directory/'dtc_db.pack').read_bytes() != db:
            note('STOP', '預覽故障庫與版本庫不符')
        if unpack((directory/'diagnostic_i18n.pack').read_bytes()) != cat:
            note('STOP', '預覽詞庫與建置結果不符')
        locale = json.loads((directory/'kit/locale.json').read_bytes())
        if locale.get('language') != 'zh-TW' or locale.get('strings') != ui:
            note('STOP', '預覽介面與繁中詞庫不符')
    for k, v in prior.items():
        if ov.get(k) != v:
            note('STOP', '既有診斷覆寫變更或遺失', k, ov.get(k, ''), v)
    for k, v in ov.items():
        if not v.strip() or cat.get(k) != v:
            note('STOP', '覆寫未生效', k, v)
        elif k not in keys:
            note('REVIEW', '覆寫未對應現行資料庫', k, v)
    for k in sorted(keys):
        v = cat.get(k, '')
        if not v.strip():
            note('STOP', '缺少診斷翻譯', k)
            continue
        if re.search('<unk>|⁇|�', v) or builder.normalize(k) not in cat:
            note('STOP', '診斷字串格式異常', k, v)
        for regex, item in [(NUM, '數字'), (HEX, '十六進位編號')]:
            if Counter(regex.findall(k)) - Counter(regex.findall(v)):
                note('STOP', item+'遺失', k, v)
        if k not in old_keys:
            note('REVIEW', '新增故障說明', k, v, '' if HAN.search(v) else '確認是否為識別碼')
        elif full.get(k) != old_full.get(k) or ov.get(k) != prior.get(k):
            note('REVIEW', '診斷譯文變更', k, v, prior.get(k, old_full.get(k, '')))
        for src, target, hint in RULES:
            if target.search(v) and src.search(k):
                note('REVIEW', '診斷用詞', k, v, hint)
    for k in sorted(old_keys-keys):
        note('REVIEW', '故障庫已移除', k)
    for k in sorted(ui.keys() | old_ui.keys()):
        v = ui.get(k, '')
        if k not in ui or not v.strip():
            note('STOP', '介面翻譯遺失', k)
        elif v != old_ui.get(k):
            note('REVIEW', '新增介面' if k not in old_ui else '介面譯文變更', k, v, old_ui.get(k, ''))
        for src, target, hint in RULES:
            if target.search(v) and src.search(k):
                note('REVIEW', '介面用詞', k, v, hint)
    rows.sort(key=lambda r: (r[0]!='STOP', r[1].endswith('用詞'), r[1], r[2]))
    output.mkdir(parents=True, exist_ok=True)
    with (output/'Review.tsv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter='\t')
        writer.writerow(['等級', '類別', '原文', '目前譯文', '提示或先前譯文'])
        writer.writerows([safe(x) for x in row] for row in rows)
    stats = dict(base=sha, database=len(keys), overrides=len(ov), ui=len(ui),
                 added=len(keys-old_keys), removed=len(old_keys-keys), preview=preview,
                 stop=sum(r[0]=='STOP' for r in rows), review=sum(r[0]=='REVIEW' for r in rows),
                 categories=dict(Counter(r[1] for r in rows)))
    report = json.dumps(stats, ensure_ascii=False, indent=2)
    (output/'Summary.json').write_text(report+'\n', encoding='utf-8')
    print(report, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write('## ID7 繁中診斷與介面檢查\n\n')
            f.write(f"故障說明 {len(keys)} 筆，覆寫 {len(ov)} 筆。STOP {stats['stop']}，REVIEW {stats['review']}。\n\n")
            f.write('以下最多列 200 筆，優先顯示錯誤與變更。\n\n<pre>\n')
            for row in rows[:200]:
                f.write(html.escape(' | '.join(safe(x)[:220] for x in row))+'\n')
            f.write('</pre>\n')
    if stats['stop']:
        raise SystemExit('STOP: check Review.tsv')
    return stats


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--base', default='HEAD')
    args.add_argument('--output', type=Path)
    args.add_argument('--preview', action='store_true')
    opts = args.parse_args()
    dest = opts.output or Path(tempfile.mkdtemp(prefix='ID7-TW-'))
    print('Report folder:', dest)
    audit(opts.base, dest, opts.preview)
