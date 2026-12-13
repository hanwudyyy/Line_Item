"""Recompute a downloaded result using its original CSV."""
import argparse
import hashlib
import json
from pathlib import Path

from .core import verify
from .samples import SAMPLES, load_sample


def resolve_input(saved, csv_path=None):
    if csv_path is not None:
        return csv_path.read_bytes()
    for key in SAMPLES:
        blob, _, _ = load_sample(key)
        if hashlib.sha256(blob).hexdigest() == saved['dataset']:
            return blob
    raise ValueError('未找到对应样本，请使用 --csv 指定原始 CSV')


def main():
    parser = argparse.ArgumentParser(description='复算下载的财报研究记录')
    parser.add_argument('result', type=Path)
    parser.add_argument('--csv', type=Path)
    args = parser.parse_args()
    saved = json.loads(args.result.read_text(encoding='utf-8'))
    try:
        verify(resolve_input(saved, args.csv), saved)
    except (ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f'复算失败。{exc}\n')
    print('复算一致', saved['id'])


if __name__ == '__main__':
    main()
