"""Peer scope must be explicit or safely inherited in both parsing modes."""
from copy import deepcopy

import pytest

from finance_lab.intent import ModelIntentBackend, interpret_question
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot


@pytest.fixture(scope='module')
def catalog(tmp_path_factory):
    db = tmp_path_factory.mktemp('peer_language') / 'catalog.duckdb'
    raw, _, meta = load_sample('c15')
    snap = import_snapshot(db, raw, meta, sample_key='c15')
    return get_snapshot_coverage(db, snap['snapshot_id'])


ALL = dict(task='peer_compare', sample='c15', year=2024, industry='酒、饮料和精制茶制造业',
           company_code='600809', metric='debt_to_assets', order='desc')
WHITE = dict(ALL, sub_industry='白酒')
CUSTOM = dict(ALL, peer_codes=['600809', '600519', '000858'])
QINGDAO = dict(ALL, company_code='600600')
BEER = dict(QINGDAO, sub_industry='啤酒')
SOFT = dict(ALL, company_code='000848', sub_industry='软饮料')
OTHER = dict(ALL, company_code='000869', sub_industry='其他酒类')


class UnscopedModel:
    """Deliberately omit the restriction and echo a possibly stale company and year."""
    def __init__(self):
        self.call_logs = []

    def complete_json(self, system_prompt, user_payload, *, prompt_version):
        return {
            'parsed': {'status': 'executable', 'plan': dict(ALL, order='asc')},
            'meta': {'model': 'offline', 'raw_text': '', 'prompt_version': prompt_version},
        }


# None as a parent starts a new question. None as a result requires clarification.
CASES = [
    # Sector boundaries and company names
    (None, '白酒公司里，汾酒2024年资产负债率从高到低排第几呀？', WHITE),
    (None, '2024 年，在白酒企业中，山西汾酒的资产负债率降序排名是多少？', WHITE),
    (None, '请问，2024 年汾酒的资产负债率在白酒板块里从高到低排第几？', WHITE),
    (None, '麻烦查一下白酒企业中，山西汾酒2024年的资产负债率从高到低排第几？', WHITE),
    (None, '2024年山西汾酒的资产负债率从高到低排第几？只看白酒企业。', WHITE),
    (None, '只看 白酒 企业 , ２０２４ 年 ６００８０９ 的资产负债率 从高到低 排第几 ?', WHITE),
    (None, '细分行业：白酒；2024年600809资产负债率从高到低排名第几？', WHITE),
    (None, '2024年汾酒在白酒上市公司中的资产负债率排名，从高到低。', WHITE),
    (None, '2024年山西汾酒资产负债率在全部 C15 企业中从高到低排第几？', ALL),
    (None, '2024年青岛啤酒资产负债率在同业里从高到低排第几？', QINGDAO),
    (None, '啤酒板块中，2024年的青啤资产负债率从高到低排第几？', BEER),
    (None, '仅看啤酒企业，600600 在 2024 年的资产负债率降序排名？', BEER),
    (None, '请问软饮料公司里，2024年承德露露的资产负债率从高到低排第几啊？', SOFT),
    (None, '张裕A在其他酒类企业里，2024年资产负债率从高到低排第几？', OTHER),
    # Explicit lists with duplicate aliases and tickers
    (None, '只比较600809、000858、600519、汾酒，2024年山西汾酒的资产负债率从高到低排第几？', CUSTOM),
    (None, '自选公司：贵州茅台、山西汾酒、五粮液、茅台。2024年汾酒的资产负债率降序排名？', CUSTOM),
    (None, '2024年汾酒的资产负债率在五粮液、贵州茅台和山西汾酒中从高到低排第几？', CUSTOM),
    (None, '2024年山西汾酒资产负债率从高到低排第几？只选汾酒，茅台，五粮液，600519。', CUSTOM),
    (None, '自选 600809、贵州茅台、000858、五粮液，2024年茅台的资产负债率从高到低排第几？', dict(CUSTOM, company_code='600519')),
    (None, '汾酒、茅台、五粮液三家公司中，2024年五粮液的资产负债率降序排名？', dict(CUSTOM, company_code='000858')),
    # Short edits and scope restoration
    (ALL, '那么，白酒行业里呢？', WHITE),
    (ALL, '仅比较白酒企业吧。', WHITE),
    (ALL, '改成白酒板块的排名呢？', WHITE),
    (ALL, '请只看白酒公司，谢谢！', WHITE),
    (ALL, '在白酒企业里排第几呀？', WHITE),
    (ALL, '自选汾酒、贵州茅台、000858、600809吧', CUSTOM),
    (ALL, '仅看汾酒、茅台和五粮液的排名', CUSTOM),
    (ALL, '只比较山西汾酒、茅台、五粮液这三家呢？', CUSTOM),
    (ALL, '那 2023 年在白酒企业中呢？', dict(WHITE, year=2023)),
    (ALL, '换成 2023 年，只看白酒吧！', dict(WHITE, year=2023)),
    (WHITE, '2023 年的排名呢？', dict(WHITE, year=2023)),
    (WHITE, '那上一年呢？', dict(WHITE, year=2023)),
    (dict(WHITE, year=2023), '恢复全部 C15 吧。', dict(ALL, year=2023)),
    (dict(WHITE, year=2023), '回到全行业的排名呢？', dict(ALL, year=2023)),
    (dict(CUSTOM, year=2023), '取消范围限制', dict(ALL, year=2023)),
    (CUSTOM, '换成2023年吧？', dict(CUSTOM, year=2023)),
    (dict(CUSTOM, year=2023), '改查贵州茅台。', dict(CUSTOM, company_code='600519', year=2023)),
    (dict(CUSTOM, year=2023), '换成白酒行业吧。', dict(WHITE, year=2023)),
    # Changing the target or sort order
    (WHITE, '换成青岛啤酒，只看啤酒企业呢？', BEER),
    (dict(WHITE, year=2023), '2024 年青啤在啤酒企业中呢？', BEER),
    (WHITE, '只看啤酒板块，改查2023年的青岛啤酒。', dict(BEER, year=2023)),
    (BEER, '改查汾酒，换成白酒公司吧。', WHITE),
    (WHITE, '改为从低到高排名。', dict(WHITE, order='asc')),
    (dict(WHITE, order='asc'), '那 2023 年呢？', dict(WHITE, year=2023, order='asc')),
    (dict(WHITE, year=2023, order='asc'), '恢复全部行业。', dict(ALL, year=2023, order='asc')),
    (dict(CUSTOM, order='asc'), '换成降序', CUSTOM),
    (ALL, '只看白酒，2023 年从低到高排第几？', dict(WHITE, year=2023, order='asc')),
    (dict(WHITE, order='asc'), '那只看汾酒、茅台、五粮液呢？', dict(CUSTOM, order='asc')),
    # Unknown or conflicting intent must not produce a candidate
    (None, '请问黄酒企业中，2024年汾酒的资产负债率从高到低排第几？', None),
    (None, '请问啤酒企业中，2024年山西汾酒的资产负债率从高到低排第几？', None),
    (None, '2024年汾酒在葡萄酒板块的资产负债率从高到低排第几？', None),
    (None, '自选汾酒、五粮液、幽灵酒业，2024年汾酒的资产负债率降序排名？', None),
    (None, '只看茅台、五粮液，2024年山西汾酒的资产负债率从高到低排第几？', None),
    (None, '只看白酒和啤酒公司，2024年汾酒资产负债率从高到低排第几？', None),
    (WHITE, '仅看黄酒公司，改成 2023 年。', None),
    (WHITE, '那 2023 年在黄酒板块呢？', None),
    (WHITE, '2023年改查幽灵酒业。', None),
    (WHITE, '2023年只选汾酒、999999、五粮液呢？', None),
    (WHITE, '换成 2023 年，只看啤酒企业。', None),
    (CUSTOM, '换成2023年的青岛啤酒。', None),
    (ALL, '2023年只看白酒，同时只看啤酒。', None),
    (WHITE, '2023 年恢复全行业，但仅看白酒。', None),
    (WHITE, '2023年从高到低和从低到高都排一下。', None),
    (ALL, '只看白酒，比较2022年和2023年的排名。', None),
    (ALL, '只选汾酒、茅台、五粮液，同时仅看白酒企业。', None),
    (ALL, '只选汾酒、茅台、五粮液、茅台假名呢？', None),
    (ALL, '只看自选名单，名单为空。', None),
    (None, '只看白酒企业，2024年幽灵酒业的资产负债率从高到低排第几？', None),
    # Year edits with abbreviated or ambiguous subjects
    (WHITE, '2023年黄酒行业呢？', None),
    (WHITE, '2023年在黄酒行业呢？', None),
    (WHITE, '2023年黄酒呢？', None),
    (WHITE, '2023年白酒或啤酒行业呢？', None),
    (WHITE, '2023年，幽灵酒业呢？', None),
    (WHITE, '2023年的幽灵酒业呢？', None),
    (WHITE, '恢复全部公司呢？', ALL),
    (WHITE, '取消白酒限制', ALL),
    (WHITE, '2023年改查山西汾酒。', dict(WHITE, year=2023)),
    (WHITE, '2023年改查青岛啤酒，换成啤酒企业。', dict(BEER, year=2023)),
    (WHITE, '2023年，查汾酒吧。', dict(WHITE, year=2023)),
    (WHITE, '2023年，芙蓉股份呢？', None),
    (WHITE, '2023年，汾酒假名呢？', None),
    (WHITE, '换成2024年的啤酒企业，查询青岛啤酒', BEER),
    (dict(ALL, year=2023), '只看汾酒、茅台、五粮液、汾酒，换成2024年', CUSTOM),
    # Restore all companies from a restricted parent
    (WHITE, '恢复全行业', ALL),
    (WHITE, '那全行业呢？', ALL),
    (WHITE, '改为全行业', ALL),
    (WHITE, '换回全行业吧', ALL),
    (WHITE, '取消白酒限制，按从低到高排名', dict(ALL, order='asc')),
    (WHITE, '回到全部C15', ALL),
    (WHITE, '那在整个行业里呢？', ALL),
    (WHITE, '按全行业排序', ALL),
    (WHITE, '2023 年全部 C15 呢', dict(ALL, year=2023)),
    (WHITE, '2023年按全行业降序', dict(ALL, year=2023)),
    (WHITE, '2023年恢复全行业，从低到高', dict(ALL, year=2023, order='asc')),
    (WHITE, '2023年，全部行业的排名', dict(ALL, year=2023)),
    (WHITE, '只看全部 C15 企业', ALL),
    (WHITE, '换成全 C15', ALL),
    (WHITE, '改回整个 C15 样本', ALL),
    (WHITE, '恢复全部行业后排第几？', ALL),
    (WHITE, '比较全部行业样本', ALL),
    (WHITE, '那放到全行业比较呢？', ALL),
    (WHITE, '恢复到全部 C15', ALL),
    (WHITE, '那整个C15行业呢？', ALL),
    # Unsupported edits cannot silently reuse the white liquor group
    (WHITE, '2023年黄酒行业里排第几？', None),
    (WHITE, '2023年只看黄酒', None),
    (WHITE, '换成证券行业，2023年', None),
    (WHITE, '2023年，换成证券行业', None),
    (WHITE, '证券行业，2023年', None),
    (WHITE, '2023年黄酒公司从低到高呢？', None),
    (WHITE, '黄酒行业从低到高排第几？', None),
    (WHITE, '在黄酒公司里降序', None),
    (WHITE, '改成黄酒，升序', None),
    (WHITE, '2023年在葡萄酒板块呢？', None),
    (WHITE, '2023年选汾酒和错误酒厂', None),
    (WHITE, '2023年，啤酒或者白酒？', None),
    (WHITE, '2023年，未知公司降序', None),
    (WHITE, '2023年只看汾酒、茅台、假公司', None),
    (WHITE, '2023年，升序还是降序', None),
    (WHITE, '从低到高、从高到低都试试', None),
    (WHITE, '2023年换成白酒和啤酒的排名', None),
    # Reverse the order without changing the group
    (WHITE, '按升序', dict(WHITE, order='asc')),
    (WHITE, '升序吧', dict(WHITE, order='asc')),
    (WHITE, '由低到高排序', dict(WHITE, order='asc')),
    (WHITE, '改成从低到高', dict(WHITE, order='asc')),
    (WHITE, '按从低到高来排', dict(WHITE, order='asc')),
    (WHITE, '正序', dict(WHITE, order='asc')),
    (WHITE, '从小到大', dict(WHITE, order='asc')),
    (WHITE, '从低到高再排一次', dict(WHITE, order='asc')),
    (WHITE, '升序排第几', dict(WHITE, order='asc')),
    (WHITE, '改成升序吧', dict(WHITE, order='asc')),
    (WHITE, '2023年从低到高排列', dict(WHITE, year=2023, order='asc')),
    (WHITE, '2023 年按升序排第几', dict(WHITE, year=2023, order='asc')),
]


@pytest.mark.parametrize('mode', ['rule', 'model'])
@pytest.mark.parametrize('parent,question,expected', CASES, ids=[f'case-{i:02}' for i in range(1, len(CASES) + 1)])
def test_peer_language(catalog, mode, parent, question, expected):
    backend = ModelIntentBackend(UnscopedModel()) if mode == 'model' else None
    result = interpret_question(question, catalog, backend=backend, parent_plan=deepcopy(parent),
                                parent_plan_id='previous' if parent else None)
    if expected is None:
        assert result['status'] == 'clarify'
        assert not result.get('plan') and not result['requires_confirmation']
        assert result['clarification']['question']
        return
    assert result['requires_confirmation'], result.get('summary_zh')
    actual = result['plan']
    # List order is immaterial. Duplicate codes are not.
    assert sorted(actual.get('peer_codes', [])) == sorted(expected.get('peer_codes', []))
    assert {k: v for k, v in actual.items() if k != 'peer_codes'} == {
        k: v for k, v in expected.items() if k != 'peer_codes'
    }
