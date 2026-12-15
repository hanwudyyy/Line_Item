"""Local sample catalogue used by the UI and the replay command.

Built-in A-share samples are fixed; EDGAR industry samples built under
``samples/edgar/<key>/`` are discovered on access, so samples built while the
server runs are immediately usable by reports and offline replay.
"""
from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path

from .core import DEMO, ROOT
from .import_csv import load_pair

ANNUAL = ROOT / 'samples/annual_reports/panel.csv'
C15_OFFICIAL = ROOT / 'samples/c15_2021_2024/panel.csv'
EDGAR_ROOT = ROOT / 'samples/edgar'
CN_ROOT = ROOT / 'samples/cn'

BUILTIN_SAMPLES: dict[str, tuple[str, Path, str]] = {
    'demo': ('模拟样本（六家公司）', DEMO, '制造业'),
    'annual': ('公开年报（两家白酒企业）', ANNUAL, '白酒样本'),
    'c15': ('C15 官方实测面板（36家酒饮企业，2021–2024）', C15_OFFICIAL, '酒、饮料和精制茶制造业'),
}


def _edgar_samples() -> dict[str, tuple[str, Path, str]]:
    out: dict[str, tuple[str, Path, str]] = {}
    metas = sorted(m for root in (EDGAR_ROOT, CN_ROOT) if root.is_dir() for m in root.glob('*/panel.json'))
    for meta_p in metas:
        csv_p = meta_p.with_suffix('.csv')
        if not csv_p.is_file():
            continue
        try:
            meta = json.loads(meta_p.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        key = meta_p.parent.name
        industry = ''
        try:
            first = csv_p.read_text(encoding='utf-8').splitlines()[1]
            industry = first.split(',')[2]
        except (OSError, IndexError):
            pass
        out[key] = (str(meta.get('title') or key), csv_p, industry)
    return out


class _SampleRegistry(Mapping):
    """key -> (title, csv path, default industry); re-scans EDGAR samples on access."""

    def _all(self) -> dict[str, tuple[str, Path, str]]:
        return {**BUILTIN_SAMPLES, **_edgar_samples()}

    def __getitem__(self, key: str) -> tuple[str, Path, str]:
        if key in BUILTIN_SAMPLES:
            return BUILTIN_SAMPLES[key]
        return _edgar_samples()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())

    def __contains__(self, key: object) -> bool:
        return key in BUILTIN_SAMPLES or key in _edgar_samples()


SAMPLES = _SampleRegistry()


def load_sample(key):
    _, path, industry = SAMPLES[key]
    blob, metadata = load_pair(path, path.with_suffix('.json'))
    return blob, industry, metadata


def sample_metadata(key: str) -> dict:
    _, path, _ = SAMPLES[key]
    return json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
