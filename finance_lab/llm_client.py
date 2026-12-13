"""Shared LLM client with explicit configuration, timeouts, and call logging."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests

DEFAULT_DOTENV = Path(__file__).resolve().parents[1] / '.env'


def _read_dotenv(dotenv_path: Path | str) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a local .env file without mutating os.environ."""
    path = Path(dotenv_path)
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].strip()
        if '=' not in line:
            continue
        key, val = line.split('=', 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


class LLMServiceError(RuntimeError):
    """Explicit error raised when the model service is misconfigured, unavailable, or invalid."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    api_key: str
    model: str
    timeout_s: float = 30.0
    temperature: float = 0.0

    @classmethod
    def from_env(cls, dotenv_path: Path | str | None = DEFAULT_DOTENV) -> 'LLMConfig':
        dotenv_vals = _read_dotenv(dotenv_path) if dotenv_path is not None else {}

        def _get(name: str, default: str = '') -> str:
            env_val = os.getenv(name, '').strip()
            if env_val:
                return env_val
            return dotenv_vals.get(name, default).strip()

        base_url = _get('LLM_BASE_URL')
        api_key = _get('LLM_API_KEY')
        model = _get('LLM_MODEL')
        provider = _get('LLM_PROVIDER', 'openai_compatible') or 'openai_compatible'
        timeout_raw = _get('LLM_TIMEOUT_SECONDS', '30') or '30'

        missing = [
            name
            for name, val in (('LLM_BASE_URL', base_url), ('LLM_API_KEY', api_key), ('LLM_MODEL', model))
            if not val
        ]
        if missing:
            raise LLMServiceError(
                'missing_config',
                f"缺少真实模型环境变量: {', '.join(missing)}。请配置后重试，或选择手动编辑/规则预填。",
            )
        try:
            timeout_s = float(timeout_raw)
        except ValueError as exc:
            raise LLMServiceError('missing_config', f'LLM_TIMEOUT_SECONDS 非法: {timeout_raw!r}') from exc
        if timeout_s <= 0:
            raise LLMServiceError('missing_config', 'LLM_TIMEOUT_SECONDS 必须大于 0')

        return cls(
            provider=provider,
            base_url=base_url.rstrip('/'),
            api_key=api_key,
            model=model,
            timeout_s=timeout_s,
        )


def _strip_json_fence(text: str) -> str:
    stripped = text.strip()
    fence = re.match(r'^```(?:json)?\s*(.*?)\s*```$', stripped, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    return stripped


class LLMClient:
    """OpenAI-compatible JSON completion client with pluggable transport for testing."""

    def __init__(
        self,
        config: LLMConfig,
        transport: Callable[[str, dict[str, str], dict[str, Any], float], dict[str, Any]] | None = None,
    ):
        self.config = config
        self._transport = transport
        self.call_logs: list[dict[str, Any]] = []

    def _default_transport(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_s: float,
    ) -> dict[str, Any]:
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout_s)
        except requests.Timeout as exc:
            raise LLMServiceError('timeout', f'模型服务超时（>{timeout_s}s）') from exc
        except requests.RequestException as exc:
            raise LLMServiceError('http_error', f'模型服务连接失败: {type(exc).__name__}') from exc

        if resp.status_code >= 400:
            raise LLMServiceError('http_error', f'模型服务返回异常状态码 {resp.status_code}')
        try:
            return resp.json()
        except ValueError as exc:
            raise LLMServiceError('invalid_json', '模型服务响应不是合法 JSON') from exc

    def complete_json(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        *,
        prompt_version: str,
    ) -> dict[str, Any]:
        """Call the model for a structured JSON object and record call metadata."""
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = {
            'Authorization': f'Bearer {self.config.api_key}',
            'Content-Type': 'application/json',
        }
        payload = {
            'model': self.config.model,
            'temperature': self.config.temperature,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False)},
            ],
        }
        live_call = self._transport is None
        started = time.perf_counter()
        raw_text: str | None = None
        usage: dict[str, Any] | None = None
        error_info: str | None = None

        try:
            transport = self._transport or self._default_transport
            response = transport(url, headers, payload, self.config.timeout_s)
            usage = response.get('usage')
            choices = response.get('choices') or []
            if not choices or not isinstance(choices[0], dict):
                raise LLMServiceError('invalid_json', '模型响应缺少 choices[0]')
            message = choices[0].get('message') or {}
            content = message.get('content')
            if not isinstance(content, str) or not content.strip():
                raise LLMServiceError('invalid_json', '模型响应 content 为空')
            raw_text = content
            cleaned = _strip_json_fence(content)
            parsed = json.loads(cleaned)
            if not isinstance(parsed, dict):
                raise LLMServiceError('invalid_json', '模型输出 JSON 必须为对象')
        except LLMServiceError as exc:
            error_info = f'{exc.code}: {exc}'
            raise
        except json.JSONDecodeError as exc:
            error_info = f'invalid_json: {exc}'
            raise LLMServiceError('invalid_json', '模型返回文本无法解析为 JSON 对象') from exc
        finally:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            self.call_logs.append(
                {
                    'model': self.config.model,
                    'provider': self.config.provider,
                    'prompt_version': prompt_version,
                    'latency_ms': latency_ms,
                    'live_call': live_call,
                    'raw_text': raw_text,
                    'usage': usage,
                    'error': error_info,
                }
            )

        return {
            'parsed': parsed,
            'meta': dict(self.call_logs[-1]),
        }
