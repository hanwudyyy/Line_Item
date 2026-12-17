import type { TaskId } from '../types';

export const TASK_LABEL: Record<TaskId, string> = {
  compare: '分组比较',
  peer_compare: '同业排名',
  screen: '条件筛选',
  dupont: '杜邦分解',
  company_lookup: '单公司查询',
  financial_checks: '五项财务变化检查',
};

export const TASK_ICON: Record<TaskId, string> = {
  compare: '⇄',
  peer_compare: '≣',
  screen: '⊻',
  dupont: '∏',
  company_lookup: '◷',
  financial_checks: '✓',
};

export const OP_ZH: Record<string, string> = { gt: '高于', ge: '不低于', lt: '低于', le: '不高于' };
export const OP_SYM: Record<string, string> = { gt: '>', ge: '≥', lt: '<', le: '≤' };
export const EVENT_ZH: Record<string, string> = { decrease: '下降', increase: '上升', change_magnitude: '变化' };

export const SOURCE_LABEL: Record<string, { text: string; tone: 'blue' | 'amber' | 'gray' }> = {
  explicit: { text: '来自你的问题', tone: 'blue' },
  default: { text: '系统默认', tone: 'amber' },
  task_default: { text: '默认规则', tone: 'gray' },
  inherited: { text: '沿用上一步', tone: 'gray' },
};

export const STATUS_META: Record<string, { text: string; tone: 'green' | 'amber' | 'red' | 'gray' }> = {
  executable: { text: '可以计算', tone: 'green' },
  executable_with_defaults: { text: '含默认设置', tone: 'amber' },
  clarify: { text: '需要你补充', tone: 'amber' },
  missing_data: { text: '数据不足', tone: 'red' },
  rejected: { text: '超出能力范围', tone: 'red' },
  invalid_plan: { text: '方案无效', tone: 'red' },
  backend_error: { text: '解析失败', tone: 'red' },
};

export function isNum(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v);
}

export function fmtNum(v: unknown, digits = 2): string {
  if (!isNum(v)) return '—';
  return v.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtSigned(v: unknown, digits = 2): string {
  if (!isNum(v)) return '—';
  const s = fmtNum(Math.abs(v), digits);
  if (Math.abs(v) < 0.5 * 10 ** -digits) return s;
  return v > 0 ? `+${s}` : `−${s}`;
}

/* 金额币种：指标字典里的“元”表示“金额”，实际币种由当前数据集决定（A 股为人民币，美股为美元）。 */
let currencyName = '元';

export function setCurrency(datasetUnit?: string | null): void {
  currencyName = datasetUnit === 'USD' ? '美元' : '元';
}

export function currencyLabel(): string {
  return currencyName;
}

export function isMoneyUnit(unit?: string | null): boolean {
  return unit === '元' || unit === '万元' || unit === 'USD';
}

export function fmtMoney(v: unknown, unit: string | null = '元'): string {
  if (!isNum(v)) return '—';
  const base = unit === '万元' ? v * 1e4 : v;
  const abs = Math.abs(base);
  if (abs >= 1e8) return `${fmtNum(base / 1e8, 2)} 亿${currencyName}`;
  if (abs >= 1e4) return `${fmtNum(base / 1e4, 2)} 万${currencyName}`;
  return `${fmtNum(base, 0)} ${currencyName}`;
}

/** Format a metric value with its dictionary unit. */
export function fmtValue(v: unknown, unit?: string | null, digits = 2): string {
  if (!isNum(v)) return '—';
  switch (unit) {
    case '%':
      return `${fmtNum(v, digits)}%`;
    case 'percentage_point':
      return `${fmtSigned(v, digits)} pp`;
    case '次':
      return `${fmtNum(v, 3)} 次`;
    case '天':
      return `${fmtNum(v, 1)} 天`;
    case 'ratio':
      return fmtNum(v, digits);
    case '元':
    case '万元':
    case 'USD':
      return fmtMoney(v, unit);
    default:
      return fmtNum(v, digits);
  }
}

export function fmtDelta(v: unknown, unit?: string | null, digits = 2): string {
  if (!isNum(v)) return '—';
  if (unit === '%' || unit === 'percentage_point') return `${fmtSigned(v, digits)} 个百分点`;
  if (isMoneyUnit(unit)) return `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmtMoney(Math.abs(v), unit)}`;
  return fmtSigned(v, unit === '次' ? 3 : digits);
}

export function unitSuffix(unit?: string | null): string {
  if (unit === '%') return '%';
  if (unit === 'percentage_point') return ' 个百分点';
  if (unit === '天') return ' 天';
  if (unit === '次') return ' 次';
  return '';
}

export function fmtPct(rate: unknown, digits = 1): string {
  if (!isNum(rate)) return '—';
  return `${fmtNum(rate * 100, digits)}%`;
}

export function fmtP(p: unknown): string {
  if (!isNum(p)) return '—';
  if (p < 0.001) return '< 0.001';
  return p.toFixed(3);
}

export function pReading(p: unknown): string {
  if (!isNum(p)) return '';
  if (p < 0.01) return '差异很难用偶然解释';
  if (p < 0.05) return '差异较明显';
  if (p < 0.1) return '差异有一定迹象，但证据偏弱';
  return '差异可能只是偶然，不足以下结论';
}

export function shortId(id?: string | null): string {
  return id ? id.replace(/^(ST|PL|RS|CL|MC|AR)_/, '') : '—';
}

export function clsx(...xs: Array<string | false | null | undefined>): string {
  return xs.filter(Boolean).join(' ');
}
