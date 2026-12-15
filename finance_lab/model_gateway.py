"""研究过程中所有模型请求的统一入口（G2-02）。

- 发送前占用额度：一次研究授权 N 次请求，网关保证实际发出的请求数不超过 N
  （模型客户端内部的自动重试关闭，重试由网关负责并计入额度）。
- 预留额度：规划与审视必须为结论撰写留出 ``reserve`` 次；额度为零时结论改由程序生成。
- 记录每次请求的角色、提示版本、是否成功、错误、耗时和 token 用量；用量拿不到时记为未知。
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from .llm_client import LLMServiceError


class ModelBudgetExceeded(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def empty_usage() -> dict[str, Any]:
    return {'model_calls': 0, 'successes': 0, 'failures': 0, 'latency_ms': 0.0,
            'prompt_tokens': 0, 'completion_tokens': 0, 'tokens_known': True}


class ModelGateway:
    def __init__(self, client: Any, record: dict[str, Any]):
        self.client = client
        self.record = record
        usage = record.setdefault('usage', {})
        for k, v in empty_usage().items():
            usage.setdefault(k, v)
        record.setdefault('model_calls', [])
        # 关闭客户端内部的网络重试：每次重试都必须经过网关并计入额度
        if hasattr(client, 'transport_retries'):
            client.transport_retries = 0

    @property
    def limit(self) -> int:
        return int(self.record['budget']['model_calls'])

    def remaining(self) -> int:
        return max(0, self.limit - int(self.record['usage']['model_calls']))

    def call(self, role: str, system: str, payload: dict[str, Any], prompt_version: str, *,
             reserve: int = 0, timeout_s: float | None = None) -> dict[str, Any]:
        """发送一次请求；额度不足（考虑预留）时抛出 ModelBudgetExceeded，不发送。"""
        if self.remaining() - reserve <= 0:
            raise ModelBudgetExceeded(f'模型调用额度不足（已用 {self.record["usage"]["model_calls"]}/{self.limit}，需预留 {reserve} 次）')
        from .research_progress import checkpoint
        checkpoint({'planner': '模型正在规划', 'reviewer': '模型正在审视结果', 'writer': '模型正在撰写结论'}.get(role, '请求模型'))
        usage = self.record['usage']
        usage['model_calls'] += 1  # 发送前占用
        started = time.perf_counter()
        entry: dict[str, Any] = {'role': role, 'prompt_version': prompt_version, 'at': _now(), 'ok': False}
        try:
            kwargs = {'prompt_version': prompt_version}
            if timeout_s is not None:
                kwargs['timeout_s'] = timeout_s
            resp = self.client.complete_json(system, payload, **kwargs)
        except LLMServiceError as exc:
            usage['failures'] += 1
            entry.update(error=f'{exc.code}: {exc}', latency_ms=round((time.perf_counter() - started) * 1000, 1))
            usage['latency_ms'] = round(usage['latency_ms'] + entry['latency_ms'], 1)
            self.record['model_calls'].append(entry)
            raise
        meta = resp.get('meta') or {}
        entry.update(ok=True, model=meta.get('model'), latency_ms=meta.get('latency_ms') or round((time.perf_counter() - started) * 1000, 1),
                     raw_text=meta.get('raw_text'))
        tok = meta.get('usage') or {}
        if isinstance(tok, dict) and ('prompt_tokens' in tok or 'completion_tokens' in tok):
            entry['usage'] = {'prompt_tokens': tok.get('prompt_tokens'), 'completion_tokens': tok.get('completion_tokens')}
            usage['prompt_tokens'] += int(tok.get('prompt_tokens') or 0)
            usage['completion_tokens'] += int(tok.get('completion_tokens') or 0)
        else:
            usage['tokens_known'] = False
        usage['successes'] += 1
        usage['latency_ms'] = round(usage['latency_ms'] + float(entry['latency_ms'] or 0), 1)
        self.record['model_calls'].append(entry)
        checkpoint()
        return resp['parsed']
