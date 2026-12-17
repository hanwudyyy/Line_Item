"""Extract the comparison group separately from the company whose rank is requested."""
from __future__ import annotations

import re

from .company_resolver import extract_mentioned_metrics, find_metric_mentions, resolve_company_mentions

SCOPE_KEYS = ('sub_industry', 'peer_codes')
_PEER_CUES = ('排第几', '第几名', '排名', '分位', '行业中位数', '中位数高', '中位数低', '同业', '行业里排', '业内排')
_ALL = re.compile(r'(?:恢复|改回|换回|回到|切换到|改成|换成)?(?:全部|所有|整个|全)(?:C15|行业|同行|同业|样本|公司|企业)|(?:C15|当前行业|本行业)全(?:部|行业)|恢复C15|取消(?:范围|同行|细分行业)限制', re.I)
_KEEP = re.compile(r'(?:保持|保留|沿用|继续用)(?:原来?的?|上次的?|当前的?|之前的?)?(?:比较|对比|同行)?(?:范围|名单)(?:不变)?|'
                   r'(?:比较|对比|同行)?(?:范围|名单)(?:保持)?(?:不变|照旧|不改)')
_LIMIT = re.compile(r'(?:只|仅)(?:选择|选取|包含|比较|对比|保留|考虑|限于|限|看|选|用|与|跟|和)|'
                    r'(?:比较范围|同行范围|选择|自选(?:公司|企业)?(?:名单)?|指定(?:公司|企业|名单)|细分行业(?=[:=为是]))(?:限定为|改为|换成|是|为|[:=])?|'
                    r'(?:范围|限定|限制)(?:限定)?(?:为|在)')
ASC_CUES = ('升序', '从低到高', '由低到高', '从小到大', '由小到大', '正序')
DESC_CUES = ('降序', '从高到低', '由高到低', '从大到小', '由大到小')
ASC_EXTRA = ('最低', '最少', '最小', '倒数')
DESC_EXTRA = ('最高', '最多', '最大')
_ORDER = '(?:' + '|'.join(ASC_CUES + DESC_CUES + ASC_EXTRA + DESC_EXTRA) + ')'
_EDIT = r'(?:改查|改看|换成|改为|改成|换为|换到|切换到|查询)'
_YEAR = r'(?:[12]\d{3}年|去年|上一?年)'
_SEPARATOR = re.compile(r'[、,;/]|以及|和|与|及')
_SUFFIX = r'(?:(?:这|共)?[一二两三四五六七八九十\d]+家)?(?:上市)?(?:公司|企业|细分行业|行业|板块|同行|同业)?(?:范围)?'
_END = r'(?=[,。;!?]|$|的|排名|名次|排位|位置|(?:之)?[中里内]|[12]\d{3}年|按|从高到低|从低到高|降序|升序|排第|进行比较|进行对比|相比|比较|对比)'


def is_peer_question(text: str) -> bool:
    return any(cue in text for cue in _PEER_CUES)


def normalize_scope(plan: dict) -> None:
    """Null removes a prior restriction. Keep stock codes as strings, including leading zeros."""
    for key in SCOPE_KEYS:
        if plan.get(key) is None:
            plan.pop(key, None)
    codes = plan.get('peer_codes')
    if isinstance(codes, list) and all(isinstance(c, str) for c in codes):
        plan['peer_codes'] = list(dict.fromkeys(c.strip() for c in codes))


def _company_code(token: str, companies: list[dict]) -> str | None:
    match = resolve_company_mentions(token, companies)
    # A substring hit (e.g. a misspelling that contains a valid alias) isn't a list member.
    if match['status'] == 'resolved' and token.casefold() == match['matched_term'].casefold():
        return str(match['company']['code'])
    return None


def _list_codes(raw: str, companies: list[dict]) -> list[str]:
    raw = re.sub(_SUFFIX + r'$', '', raw.strip(' :'))
    tokens = [s.strip() for s in _SEPARATOR.split(raw)]
    codes = [_company_code(token, companies) for token in tokens]
    unknown = [token for token, code in zip(tokens, codes) if not code]
    if unknown:
        raise ValueError(f"自选名单中无法确认{'、'.join(unknown) or '空白名称'}，请核对公司名称或股票代码。")
    return list(dict.fromkeys(codes))


def split_peer_scope(text: str, context: dict, parent: dict | None = None) -> tuple[str, dict | None]:
    """Return target question and explicit restriction. None inherits, {} means all.

    Called only for rankings. Keep the target outside the list so that it cannot
    accidentally be added to a list that omits it. Fail closed on invalid lists.
    """
    # Strip conversational framing at clause boundaries, before deciding whether
    # the clause names a sector, a company list, or a change of year only.
    # Keep ASCII word boundaries, including numeric tickers adjacent to a year.
    compact = re.sub(r'(?<![a-zA-Z0-9])\s+|\s+(?![a-zA-Z0-9])', '', text)
    compact = re.sub(r'(^|[,;。!?])(?:请问|请帮我看看|麻烦(?:问|查)一下|那(?:么)?|请)(?=[^,;。!?])', r'\1', compact)
    compact = re.sub(r'(?:呢|吧|啊|呀|吗|嘛|如何|怎么样|看看|的情况)+(?=[,;。!?]|$)', '', compact)
    compact = re.sub(r'([从由][低高大小])往([高低大小])', r'\1到\2', compact)
    compact = re.sub(r'年份([12]\d{3})(?!年)', r'\1年', compact)
    labels = {v for vals in (context.get('sub_industries_by_year') or {}).values() for v in vals if v}
    labels.update(c['sub_industry'] for c in context.get('companies') or [] if c.get('sub_industry'))
    labels = sorted(labels, key=lambda label: (-len(label), label))
    if labels:
        label_pattern = '|'.join(map(re.escape, labels))
        compact = re.sub(rf'取消(?:{label_pattern}){_SUFFIX}限制', '取消范围限制', compact)
    # Resolve explicit preservation before interpreting “比较范围” as a new list.
    compact, keep = _KEEP.subn('', compact)
    target, scope = _extract_scope(compact, context, labels)
    if keep:
        if not parent or scope is not None:
            raise ValueError('请确认是沿用上次比较范围，还是重新指定同行。')
        scope = {key: parent[key] for key in SCOPE_KEYS if key in parent}
    _check_remaining_scope(target, context, labels)
    # A valid year must not mask an unrecognized switch of company or industry.
    for edit in re.finditer(_EDIT + r'([^,;。!?]+)', target):
        term = re.sub(r'^(?:[12]\d{3}\s*年?|去年|上年|上一年)的?', '', edit[1]).strip()
        term = re.split(r'的|按|排第|排名|' + _ORDER + '|' + _YEAR, term, maxsplit=1)[0].strip()
        term = re.sub(r'\.US$', '', term, flags=re.I)
        if not term or term == '倒序':
            continue
        if _company_code(term, context.get('companies') or []):
            continue
        if extract_mentioned_metrics(term) and not re.search(r'企业|公司|酒业|行业', term):
            continue
        raise ValueError(f'未识别“{term}”，请核对公司、细分行业或指标。')
    return target, scope


def _check_remaining_scope(target: str, context: dict, labels: list[str]) -> None:
    # Once a restriction has been consumed, a leftover group is either unknown
    # or a second, conflicting restriction. Never let a year mask that signal.
    rest = target
    industries = {v for vals in (context.get('industries_by_year') or {}).values() for v in vals}
    for industry in sorted(industries, key=len, reverse=True):
        rest = rest.replace(industry, '')
    # Keep “黄酒行业” distinct from “比行业中位数” and “毛利率行业排名”.
    rest = re.sub(r'(?:在|的|比|与|较|跟|和|(?<=率)|(?<=额)|(?<=天数)|(?<=[A-Za-z]))'
                  r'(?:当前|本|整个)?(?:C15|同行业|同行|同业|行业|样本|业内)(?:公司|企业)?[中里内]?', '', rest, flags=re.I)
    # A year plus an unrecognized name is not a year-only edit. Strip only
    # ordinary ranking words and years; keep potential company names intact.
    companies = context.get('companies') or []
    if companies:
        codes = {c['code'] for c in companies}
        for code in re.findall(r'(?<!\d)\d{6}(?!\d)', target):
            if code not in codes:
                raise ValueError(f'当前样本没有公司代码 {code}，请核对股票代码。')
    # A known metric is not evidence that its subject exists. Resolve the
    # entire name, including when 的 is omitted or the year follows the name.
    for clause in re.split(r'[,。;!?]', rest):
        mentions = find_metric_mentions(clause)
        if not mentions:
            continue
        start, _ = mentions[0]
        subject = re.sub(rf'在?{_YEAR}(?:[和与及、至到]{_YEAR})*', '', clause.strip()[:start])
        subject = re.sub(rf'^(?:{_EDIT}|在|查|还是|看|的|按)+', '', subject).strip()
        subject = re.sub(r'(?:在?[中里内]|的|按)+$', '', subject).strip()
        if not subject or subject in ('同行', '同业', '行业', '目标公司', '该公司'):
            continue
        if len(subject) >= 2 and subject.isalnum() and not subject.isdecimal() and not _company_code(subject, companies):
            raise ValueError(f'无法确认“{subject}”，请核对公司名称、股票代码或细分行业。')
    if re.search(_YEAR + '|' + _ORDER, rest):
        for clause in re.split(r'[,。;!?]', rest):
            name = re.sub(rf'^(?:{_EDIT}|{_YEAR}的?|在|查|还是|看)+', '', clause)
            name = re.sub(rf'(?:按|改为|改成|换成)?{_ORDER}.*$', '', name)
            name = re.sub(r'(?:之?[中里内]|的?排名(?:第几)?|的?名次|的?排第几|的?位置)$', '', name)
            if not re.fullmatch(r'[\u4e00-\u9fff]{2,20}', name):
                continue
            if name in ('全行业', '行业', '谢谢', '请问', '情况', '再查一下', '再看一下', '结果', '再查', '再看'):
                continue
            if extract_mentioned_metrics(name) or _company_code(name, companies):
                continue
            raise ValueError(f'无法确认“{name}”，请核对公司名称或细分行业。')
    signal = re.search(r'[^,;。!?年在]{1,16}(?:板块|行业|范围|企业|公司)(?=之?[中里内]|的|排名|按|从|升序|降序|[,;。!?]|$)', rest)
    if signal:
        raise ValueError(f'无法确认比较范围“{signal[0]}”，请核对细分行业或自选名单。')
    if any(re.search(r'(?:^|在|年|[,、和与])' + re.escape(label) + _SUFFIX + _END, rest) for label in labels):
        raise ValueError('请只指定一个比较范围。')


def _extract_scope(compact: str, context: dict, labels: list[str]) -> tuple[str, dict | None]:
    companies = context.get('companies') or []
    # Naming the dataset or the actual industry resets a prior restriction.
    # Generic “同业” carries no such instruction.
    industries = {v for vals in (context.get('industries_by_year') or {}).values() for v in vals if v}
    for industry in sorted(industries, key=len, reverse=True):
        if industry and industry not in ('行业', '同业', '同行', '样本'):
            if industry in compact and len(industries) > 1:
                raise ValueError('样本涉及多个行业，请核对目标公司的行业范围。')
            compact = compact.replace(industry, '全行业')
    if str(context.get('sample', '')).lower() == 'c15':
        for code in re.findall(r'(?<![a-z0-9])[A-Z][0-9]{2}(?![a-z0-9])', compact, re.I):
            if code.upper() != 'C15':
                raise ValueError(f'当前样本无法确认行业代码 {code}，请核对比较范围。')
    full = _ALL.search(compact) or re.search(r'(?<![a-z0-9])C15(?![a-z0-9])', compact, re.I)
    limits = list(_LIMIT.finditer(compact))
    if len(limits) > 1 or (full and limits and limits[0].end() != full.start()):
        raise ValueError('检测到多个比较范围，请只指定全行业、一个细分行业或一份公司名单。')
    if full:
        if 'C15' in full[0].upper() and str(context.get('sample', '')).lower() != 'c15':
            raise ValueError('请先切换到 C15 数据集。')
        rest = re.sub(r'^(?:上市)?(?:企业|公司)', '', compact[full.end():])
        return compact[:full.start()] + rest, {}

    # Recognize standalone labels only. 青岛啤酒 by itself must not imply a beer-only comparison.
    label_pattern = '|'.join(map(re.escape, labels))
    if labels:
        prefix = r'(?:还是|仍然是|在|改成|改为|换成|换为|改看|换到|切换到|^|(?<=[,年])的?)'
        start = limits[0].end() if limits else 0
        pattern = (r'^:?' if limits else prefix) + f'({label_pattern})' + _SUFFIX + _END
        found = list(re.finditer(pattern, compact[start:]))
        if found:
            hit = found[0]
            rest = compact[start + hit.end():]
            if len(found) > 1 or re.match(rf'[,、和与](?:{label_pattern}){_SUFFIX}{_END}', rest):
                raise ValueError('请只指定一个细分行业。')
            before = compact[:limits[0].start()] if limits else compact[:hit.start()]
            return before + rest, {'sub_industry': hit[1]}

    if not limits:
        # A leading list may terminate with “三家公司中” without an explicit 在.
        leading = re.match(r'^([^在。;!?]+?(?:这|共)?[一二两三四五六七八九十\d]+家(?:公司|企业)?)(?:之)?[中里内]', compact)
        if leading and _SEPARATOR.search(leading[1]):
            return compact[leading.end():], {'peer_codes': _list_codes(leading[1], companies)}
        # “汾酒在汾酒、茅台和五粮液中排第几”。Never interpret an unknown group as all.
        inside = re.search(r'在([^。;!?]+?)(?:之)?[中里内](?=排|按|从|由|的|处|[,。;!?]|是|第|降|升|$)', compact)
        if inside:
            group = inside[1]
            if re.fullmatch(r'(?:当前|本|整个)?(?:C15|同行业|行业|同行|同业|样本|业内)(?:公司|企业)?', group, re.I):
                return compact, None
            if _SEPARATOR.search(group) or _company_code(group, companies):
                return compact[:inside.start()] + compact[inside.end():], {'peer_codes': _list_codes(group, companies)}
            raise ValueError(f'无法确认“{group}”的细分行业标签，请核对比较范围。')
        return compact, None

    marker = limits[0]
    tail = compact[marker.end():].lstrip(':')
    if marker[0] in ('只看', '仅看') and extract_mentioned_metrics(tail.split(',')[0].split('的')[0]) and not _SEPARATOR.search(tail):
        return compact, None

    # Stop at the question. A comma between two company names belongs to the list.
    body = re.split(rf',(?={_EDIT}?(?:{_YEAR}|升序|降序|从[高低]到[低高])|请|查询|查看|目标|[^,、]*?的(?:资产|负债|毛利|净利|营收|RO[AE]))',
                    tail, maxsplit=1)[0]
    body = re.split(r'[。;!?]|的(?:排名|名次|排位)|(?:之)?[中里内](?=排|按|从|,|$)|(?:进行)?(?:比较|对比)|相比|比$|按|降序|升序|从[高低]到[低高]|排第|排名',
                    body, maxsplit=1)[0].rstrip(',')
    if not body or (not _SEPARATOR.search(body) and not _company_code(body, companies)):
        choices = '可用细分行业为' + '、'.join(labels) if labels else '当前样本缺少细分行业标签'
        raise ValueError(f'无法确认比较范围“{body}”。{choices}。也可按公司名或代码列出名单。')
    return compact[:marker.start()] + tail[len(body):], {'peer_codes': _list_codes(body, companies)}
