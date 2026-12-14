import type { ReactNode } from 'react';
import { useCatalog } from '../../lib/catalog';
import { Disclosure } from '../ui';

export function Headline({ children }: { children: ReactNode }) {
  return <p className="headline">{children}</p>;
}

export function Excluded({ excluded }: { excluded?: Record<string, string> }) {
  const { companyLabel } = useCatalog();
  const entries = Object.entries(excluded || {});
  if (!entries.length) return null;
  return (
    <Disclosure summary={`有 ${entries.length} 家公司未纳入计算（查看原因）`}>
      <ul className="excluded-list">
        {entries.map(([code, why]) => (
          <li key={code}>
            <b>{companyLabel(code)}</b>
            <span>{why}</span>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}

export function TableWrap({ caption, children }: { caption: string; children: ReactNode }) {
  return (
    <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}>
      <table className="dtable">
        <caption className="sr-only">{caption}</caption>
        {children}
      </table>
    </div>
  );
}

export function YesNo({ v, yes = '是', no = '否' }: { v: boolean; yes?: string; no?: string }) {
  return <span className={v ? 'yn yes' : 'yn no'}>{v ? yes : no}</span>;
}
