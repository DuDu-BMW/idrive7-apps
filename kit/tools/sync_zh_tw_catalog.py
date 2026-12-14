#!/usr/bin/env python3
"""Fill missing zh-TW catalog entries from zh-CN, preserving all existing translations."""
import argparse
import json
from pathlib import Path
import re
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
LOCALES = ROOT / 'kit/runtime/locales'
PLACEHOLDER = re.compile(r'\{[^{}]+\}|%(?:\([^)]+\))?(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]')


def parse_tsv(text):
    words = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line or line.startswith('#'):
            continue
        if '\t' not in line:
            raise ValueError(f'TSV row {n}: missing tab')
        key, value = (part.strip() for part in line.split('\t', 1))
        if not key or not value or (key in words and words[key] != value):
            raise ValueError(f'TSV row {n}: empty or conflicting translation')
        words[key] = value
    return words


def review_source(source, policy):
    # Allow explicitly reviewed TW-only keys; retain the obsolete-key guard.
    merged = dict(source)
    extra = policy['translations']
    keep = policy['keepEnglish']
    if not isinstance(extra, dict) or not isinstance(keep, list) or len(set(keep)) != len(keep) or set(extra) & set(keep):
        raise ValueError('Invalid English review policy')
    for key, value in extra.items():
        if not isinstance(key, str) or not isinstance(value, str) or not key.strip() or not value.strip():
            raise ValueError('Empty review entry')
        if Counter(PLACEHOLDER.findall(key)) != Counter(PLACEHOLDER.findall(value)):
            raise ValueError('Reviewed placeholder mismatch: ' + key)
        merged.setdefault(key, value)
    return merged


def complete_catalog(source, existing_text, convert):
    existing = parse_tsv(existing_text)
    obsolete = sorted(existing.keys() - source.keys())
    if obsolete:
        raise ValueError('Existing zh-TW keys absent from zh-CN; review before removing: ' + repr(obsolete[:10]))
    additions = []
    for key, value in source.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'Invalid zh-CN entry: {key!r}')
        new = existing[key] if key in existing else convert(value)
        if not new.strip() or any(c in new for c in '\r\n\t'):
            raise ValueError(f'Invalid zh-TW entry: {key!r}')
        if Counter(PLACEHOLDER.findall(new)) != Counter(PLACEHOLDER.findall(value)):
            raise ValueError(f'Placeholder mismatch: {key!r}')
        if key not in existing:
            if any(c in key for c in '\r\n\t') or key.startswith('#') or key.strip() != key:
                raise ValueError(f'Cannot represent new key in TSV: {key!r}')
            if convert(new) != new:
                raise ValueError(f'Conversion not stable: {key!r}')
            additions.append((key, new))
    if not additions:
        return existing_text, additions
    result = existing_text + ('' if existing_text.endswith('\n') else '\n')
    result += ''.join(k + '\t' + v + '\n' for k, v in additions)
    assert parse_tsv(result) == {**existing, **dict(additions)}
    return result, additions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    from opencc import OpenCC
    cc = OpenCC('s2tw')
    def convert(value):
        return cc.convert(value).replace('錶', '表').replace('臺', '台')
    if args.self_test:
        old = '# keep header\nBoost pressure\t渦輪壓力\n'
        cn = {'Boost pressure': '增压压力', 'New {n}': '车辆仪表 {n}'}
        result, new = complete_catalog(cn, old, convert)
        assert result.startswith(old) and new == [('New {n}', '車輛儀表 {n}')]
        assert complete_catalog(cn, result, convert) == (result, [])
        for source in ({'New {n}': '车辆仪表 {n}'}, {'Boost pressure': '增压压力 {n}'}):
            try:
                complete_catalog(source, old, convert)
            except ValueError:
                pass
            else:
                raise AssertionError('Unsafe catalog accepted')
        reviewed = review_source(cn, {'translations': {'Average': '平均值'}, 'keepEnglish': ['rpm']})
        expanded, extra = complete_catalog(reviewed, result, convert)
        assert extra == [('Average', '平均值')]
        assert complete_catalog(reviewed, expanded, convert) == (expanded, [])
        try:
            review_source({}, {'translations': {'New {n}': '新增'}, 'keepEnglish': []})
        except ValueError:
            pass
        else:
            raise AssertionError('Reviewed placeholder mismatch accepted')
        print('PASS: reviewed English supplements, custom wording, idempotence, obsolete-key and placeholder guards')
        return
    source = json.loads((LOCALES / 'zh-CN.json').read_text(encoding='utf-8'))
    source = review_source(source, json.loads((ROOT/'kit/tools/zh_tw_english_review.json').read_text(encoding='utf-8')))
    target = LOCALES / 'zh-TW.tsv'
    old = target.read_text(encoding='utf-8')
    new, additions = complete_catalog(source, old, convert)
    for key, value in additions:
        print('ADD:', repr(key), '->', repr(value))
    if additions:
        if not args.write:
            raise SystemExit('UPDATE REQUIRED: run with --write')
        target.write_text(new, encoding='utf-8', newline='\n')
    print(f'PASS: {len(additions)} new entries; all existing translations preserved')


if __name__ == '__main__':
    main()
