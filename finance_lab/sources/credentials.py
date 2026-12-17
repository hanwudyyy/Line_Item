"""B7-0：海外来源的 API 密钥读取与脱敏。

密钥只从环境变量或本机 ``.env`` 读取，不写入缓存、日志、来源定位、导出包或错误信息。
EDINET 与 OpenDART 把密钥放在网址查询参数里，所以凡是要记录网址的地方都先过 ``redact_url``；
任何要落盘或返回给页面的文字都先过 ``redact_text``。
"""
from __future__ import annotations

import os
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..core import ROOT
from ..llm_client import _read_dotenv

# 来源编号 -> 环境变量名
KEY_ENV = {
    'edinet_api': 'EDINET_API_KEY',
    'opendart_api': 'OPENDART_API_KEY',
    'companies_house_api': 'COMPANIES_HOUSE_API_KEY',
    'jquants_api': 'JQUANTS_API_KEY',  # 请求头 x-api-key，不进网址
}
# 各接口放密钥的查询参数名（小写比较）
SECRET_PARAMS = frozenset({'subscription-key', 'crtfc_key', 'api_key', 'apikey', 'key', 'token', 'access_token'})
MASK = '***'


class MissingKey(RuntimeError):
    def __init__(self, source: str):
        super().__init__(f'未配置 {KEY_ENV.get(source, source)}，该市场暂不可取数')
        self.source = source


def api_key(source: str, *, env: dict[str, str] | None = None) -> str:
    """读取密钥；缺失时抛 ``MissingKey``（只含变量名，不含值）。"""
    name = KEY_ENV[source]
    val = (env or {}).get(name) if env is not None else (os.getenv(name) or _read_dotenv(ROOT / '.env').get(name))
    val = (val or '').strip()
    if not val:
        raise MissingKey(source)
    return val


def configured(env: dict[str, str] | None = None) -> dict[str, bool]:
    """各来源是否已配置密钥（只返回是否，不返回值）。"""
    out = {}
    for sid in KEY_ENV:
        try:
            api_key(sid, env=env)
            out[sid] = True
        except MissingKey:
            out[sid] = False
    return out


def redact_url(url: str) -> str:
    """去掉网址查询参数里的密钥值（参数名保留，便于排查）。"""
    parts = urlsplit(url)
    if not parts.query:
        return url
    q = [(k, MASK if k.lower() in SECRET_PARAMS else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit(parts._replace(query=urlencode(q, safe='*')))


_URL_RE = re.compile(r'https?://[^\s"\'<>]+')


def redact_text(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    """文字里的网址先脱敏，再把已知密钥原文替换掉（防止密钥出现在异常信息等非网址位置）。"""
    out = _URL_RE.sub(lambda m: redact_url(m.group(0)), str(text))
    for s in secrets:
        if s and len(s) >= 6:
            out = out.replace(s, MASK)
    return out
