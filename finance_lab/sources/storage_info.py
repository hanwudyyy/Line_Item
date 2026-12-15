"""已导入数据集的占用空间与删除。

每个按需构建的样本由两部分组成：
- 样本文件：``samples/edgar/<key>/`` 或 ``samples/cn/<key>/``（panel.csv、panel.json、provenance.json）；
- 原始响应缓存：``data/cache/edgar/``（按 URL 哈希）或 ``data/cache/cn/``（按报表与股票）。
缓存可能被多个样本共用（如 SEC 公司代码表），删除时只清理该样本独占的缓存文件。
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from ..core import ROOT
from ..samples import BUILTIN_SAMPLES, SAMPLES
from .base import SourceError

EDGAR_CACHE = ROOT / 'data/cache/edgar'
CN_CACHE = ROOT / 'data/cache/cn'


def _dir_bytes(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob('*') if f.is_file()) if p.is_dir() else 0


_PROV_CACHE: dict[Path, tuple[tuple[int, int], list[Path]]] = {}


def _cache_files(key: str, sample_dir: Path) -> list[Path]:
    prov_p = sample_dir / 'provenance.json'
    if not prov_p.is_file():
        return []
    st = prov_p.stat()
    sig = (st.st_mtime_ns, st.st_size)
    hit = _PROV_CACHE.get(prov_p)
    if hit and hit[0] == sig:
        return [p for p in hit[1] if p.is_file()]
    files = _cache_files_uncached(key, prov_p)
    _PROV_CACHE[prov_p] = (sig, files)
    return [p for p in files if p.is_file()]


def _cache_files_uncached(key: str, prov_p: Path) -> list[Path]:
    try:
        fetches = json.loads(prov_p.read_text(encoding='utf-8')).get('fetches') or []
    except (OSError, json.JSONDecodeError):
        return []
    files: list[Path] = []
    for f in fetches:
        if key.startswith('us_') and f.get('url'):
            h = hashlib.sha256(f['url'].encode('utf-8')).hexdigest()[:32]
            files += [EDGAR_CACHE / f'{h}.body', EDGAR_CACHE / f'{h}.meta.json']
        elif key.startswith('cn_') and f.get('cache_file'):
            body = CN_CACHE / f['cache_file']
            files += [body, body.with_suffix('.meta.json')]
    return list(dict.fromkeys(files))


def _built_keys() -> list[str]:
    return [k for k in SAMPLES if k not in BUILTIN_SAMPLES]


def storage_report() -> dict[str, Any]:
    """每个已导入样本的样本文件大小、相关缓存大小与独占缓存大小（字节）。"""
    keys = _built_keys()
    cache_of = {k: set(_cache_files(k, SAMPLES[k][1].parent)) for k in keys}
    items = []
    for k in keys:
        d = SAMPLES[k][1].parent
        others = set().union(*(v for kk, v in cache_of.items() if kk != k)) if len(keys) > 1 else set()
        excl = [p for p in cache_of[k] if p not in others]
        items.append({
            'key': k,
            'sample_bytes': _dir_bytes(d),
            'cache_bytes': sum(p.stat().st_size for p in cache_of[k]),
            'exclusive_cache_bytes': sum(p.stat().st_size for p in excl),
        })
    referenced = set().union(*cache_of.values()) if cache_of else set()
    unref = 0
    for root in (EDGAR_CACHE, CN_CACHE):
        if root.is_dir():
            unref += sum(f.stat().st_size for f in root.iterdir() if f.is_file() and f not in referenced)
    return {
        'items': items,
        'unreferenced_cache_bytes': unref,
        'total_cache_bytes': {'edgar': _dir_bytes(EDGAR_CACHE), 'cn': _dir_bytes(CN_CACHE)},
        'note': '缓存为原始响应，用于离线重建与复算；删除样本时只清理该样本独占的缓存。',
    }


def delete_sample(key: str, *, purge_cache: bool = True) -> dict[str, Any]:
    if key in BUILTIN_SAMPLES:
        raise SourceError('builtin_sample', '内置样本不能删除')
    if key not in SAMPLES:
        raise SourceError('not_found', f'数据集不存在：{key}')
    d = SAMPLES[key][1].parent
    if d.parent.resolve() not in {(ROOT / 'samples/edgar').resolve(), (ROOT / 'samples/cn').resolve()}:
        raise SourceError('forbidden', '只能删除按需导入的数据集')
    freed_cache = 0
    if purge_cache:
        mine = set(_cache_files(key, d))
        others: set[Path] = set()
        for k in _built_keys():
            if k != key:
                others |= set(_cache_files(k, SAMPLES[k][1].parent))
        for p in mine - others:
            freed_cache += p.stat().st_size
            p.unlink()
    freed_sample = _dir_bytes(d)
    shutil.rmtree(d)
    return {'key': key, 'freed_sample_bytes': freed_sample, 'freed_cache_bytes': freed_cache}


def cleanup_orphan_cache() -> dict[str, Any]:
    """删除不被任何已导入样本引用的缓存文件（例如构建时被排除公司的原始响应）。"""
    referenced: set[Path] = set()
    for k in _built_keys():
        referenced |= set(_cache_files(k, SAMPLES[k][1].parent))
    freed, n = 0, 0
    for root in (EDGAR_CACHE, CN_CACHE):
        if not root.is_dir():
            continue
        for f in root.iterdir():
            if f.is_file() and f not in referenced:
                freed += f.stat().st_size
                n += 1
                f.unlink()
    return {'freed_bytes': freed, 'files_removed': n}
