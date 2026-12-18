import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Catalog, SampleInfo, SearchResult } from '../types';
import { Spinner } from './ui';

const IMPORT_VALUE = '__import__';
const MARKET_GROUP = { jp: '日本（EDINET）', kr: '韩国（OpenDART）', uk: '英国', xm: '跨市场（各公司原币）' } as const;

/**
 * 侧栏顶部的“数据”板块：
 * - 搜公司或行业：不用先知道强生属于哪个行业，输入名字或代码就能跳到对应数据集；
 * - 当前数据集卡片：名称、公司数、年份、单位；
 * - 换数据集（下拉）与“导入/管理”入口。
 */
export function DataPanel({
  samples,
  sample,
  switching,
  catalog,
  onSampleChange,
  onManage,
  busy,
}: {
  samples: SampleInfo[];
  sample: string;
  switching: string | null;
  catalog: Catalog | null;
  onSampleChange: (key: string, company?: string) => void;
  onManage: () => void;
  busy: boolean;
}) {
  const [q, setQ] = useState('');
  const [res, setRes] = useState<SearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const text = q.trim();
    if (!text) {
      setRes(null);
      return;
    }
    setLoading(true);
    const t = window.setTimeout(async () => {
      try {
        setRes(await api.search(text));
      } catch {
        setRes({ companies: [], samples: [] });
      } finally {
        setLoading(false);
      }
    }, 200);
    return () => window.clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  const pick = (key: string, company?: string) => {
    setOpen(false);
    setQ('');
    onSampleChange(key, company);
  };

  const shown = switching || sample;
  const cur = samples.find((s) => s.key === shown);
  const cov = catalog?.coverage;
  const title = (s: SampleInfo | undefined) => (s?.title || shown).replace(/（\d+家.*$/, '').replace(/ \d{4}–\d{4}$/, '');
  const pickable = samples.filter((s) => (!s.retired && !s.hidden) || s.key === shown);
  const us = pickable.filter((s) => s.market === 'us');
  const cnCustom = pickable.filter((s) => s.market === 'cn' && s.custom);
  const cn = pickable.filter((s) => (s.market === 'cn' || !s.market) && !s.custom);
  const abroad = (['jp', 'kr', 'uk', 'xm'] as const)
    .map((m) => ({ m, items: pickable.filter((s) => s.market === m) }))
    .filter((g) => g.items.length > 0);
  const hasResults = res && (res.companies.length > 0 || res.samples.length > 0);

  return (
    <div className="side-block data-panel" aria-label="数据">
      <div className="side-head">
        <span className="side-label">数据</span>
        <button type="button" className="link-btn small" onClick={onManage} disabled={busy}>
          导入 / 管理
        </button>
      </div>

      <div className="data-search" ref={box}>
        <input
          type="search"
          className="data-search-input"
          placeholder="搜公司或行业，如 强生、JNJ、白酒"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setOpen(false);
            if (e.key === 'Enter' && res?.companies[0]) pick(res.companies[0].sample, res.companies[0].name);
          }}
          aria-label="搜索公司或行业"
          disabled={busy}
        />
        {open && q.trim() && (
          <div className="data-pop" role="listbox">
            {loading && !res && <div className="data-pop-empty"><Spinner label="查找中…" /></div>}
            {res && !hasResults && (
              <div className="data-pop-empty">
                没找到“{q.trim()}”。
                <button type="button" className="link-btn small" onClick={onManage}>
                  去导入数据 →
                </button>
              </div>
            )}
            {res?.companies.map((c) => (
              <button
                key={`${c.sample}-${c.code}`}
                type="button"
                role="option"
                aria-selected={c.sample === sample}
                className="data-pop-item"
                onClick={() => pick(c.sample, c.name)}
              >
                <span className="data-pop-name">
                  {c.name}
                  {c.ticker && <span className="data-pop-code">{c.ticker}</span>}
                </span>
                <span className="data-pop-meta">
                  {c.sample_title.replace(/（\d+家.*$/, '').replace(/\s*\d{4}–\d{4}\s*$/, '')}
                  {c.years.length === 2 && ` · ${c.years[0]}–${c.years[1]}`}
                  {c.sample === sample && ' · 当前'}
                </span>
              </button>
            ))}
            {res && res.samples.length > 0 && (
              <>
                <div className="data-pop-group">行业数据集</div>
                {res.samples.map((s) => (
                  <button key={s.sample} type="button" role="option" aria-selected={s.sample === sample} className="data-pop-item" onClick={() => pick(s.sample)}>
                    <span className="data-pop-name">{s.title}</span>
                  </button>
                ))}
              </>
            )}
          </div>
        )}
      </div>

      <div className={`data-card${switching ? ' switching' : ''}`}>
        <div className="data-card-title" title={cur?.title}>
          {title(cur)}
        </div>
        <div className="data-card-meta">
          {switching ? (
            <Spinner label={catalog ? '正在切换…' : '加载中…'} />
          ) : (
            cov && (
              <>
                {cov.company_count} 家公司 · {cov.years[0]}–{cov.years[cov.years.length - 1]} 年
                {cov.unit ? ` · ${({ USD: '美元', JPY: '日元', KRW: '韩元', MIXED: '各公司原币', 原币: '各公司原币' } as Record<string, string>)[cov.unit] || cov.unit}` : ''}
                {cov.quarter_company_count && (
                  <div title={cov.quarter_note}>季度数据覆盖 {cov.quarter_company_count} 家 · {cov.quarter_years?.[0]}–{cov.quarter_years?.at(-1)} 年</div>
                )}
              </>
            )
          )}
        </div>
        <label className="data-card-switch">
          <span className="sr-only">换数据集</span>
          <select
            className="select select-sm"
            value={shown}
            onChange={(e) => (e.target.value === IMPORT_VALUE ? onManage() : pick(e.target.value))}
            disabled={busy}
          >
            {us.length > 0 && (
              <optgroup label="美股（SEC EDGAR）">
                {us.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.title.replace(/^美股·/, '').replace(/）.*$/, '）')}
                  </option>
                ))}
              </optgroup>
            )}
            {cnCustom.length > 0 && (
              <optgroup label="A 股（自选组合）">
                {cnCustom.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.title.replace(/^A股·/, '').replace(/ \d{4}–\d{4}$/, '')}
                  </option>
                ))}
              </optgroup>
            )}
            <optgroup label="A 股对照样本">
              {cn.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.title.replace(/^A股·/, '').replace(/（证监会 [A-Z]\d+）/, '').replace(/（.*$/, '')}
                  {s.retired ? '（已退役）' : ''}
                </option>
              ))}
            </optgroup>
            {abroad.map(({ m, items }) => (
              <optgroup key={m} label={MARKET_GROUP[m]}>
                {items.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.title.replace(/^(日股|韩股|英股|跨市场)·/, '').replace(/ \d{4}–\d{4}$/, '')}
                  </option>
                ))}
              </optgroup>
            ))}
            <option value={IMPORT_VALUE}>＋ 导入或管理数据集…</option>
          </select>
        </label>
      </div>
    </div>
  );
}
