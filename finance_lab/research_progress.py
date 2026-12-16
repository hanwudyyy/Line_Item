"""Single-process research progress. No keys or results in polling responses.

模型思考链（thinking）只在研究进行中按会话与令牌读取，用于等待界面展示；不写入研究记录、不进入导出，也不作为证据。
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event, Lock


class Cancelled(Exception):
    pass


@dataclass
class Progress:
    stage: str = '准备研究'
    completed: int = 0
    total: int = 0
    cancel: Event = field(default_factory=Event)
    thinking: str = ''
    model_calls: int = 0
    model_active: bool = False

    def public(self):
        return dict(stage=self.stage, completed=self.completed, total=self.total, cancelling=self.cancel.is_set(),
                    thinking=self.thinking, model_calls=self.model_calls, model_active=self.model_active)


THINKING_MAX = 6000  # 只保留最近的思考内容，避免轮询响应过大


current: ContextVar[Progress | None] = ContextVar('research_progress', default=None)


def checkpoint(stage: str = ''):
    p = current.get()
    if p:
        if p.cancel.is_set():
            raise Cancelled()
        if stage:
            p.stage = stage


def model_started() -> bool:
    """一次模型请求开始；返回是否处在可展示进度的研究里（是则以流式接收思考内容）。"""
    p = current.get()
    if not p:
        return False
    p.model_calls += 1
    p.model_active = True
    if p.thinking:
        p.thinking = (p.thinking + '\n\n')[-THINKING_MAX:]
    return True


def model_finished() -> None:
    p = current.get()
    if p:
        p.model_active = False


def think(delta: str) -> None:
    """追加模型的思考内容（流式收到的 reasoning_content 片段）。"""
    p = current.get()
    if p and delta:
        p.thinking = (p.thinking + delta)[-THINKING_MAX:]


class ProgressRegistry:
    def __init__(self):
        self.lock = Lock()
        self.running = {}

    @contextmanager
    def track(self, session, token):
        p = Progress()
        key = (session, token)
        with self.lock:
            if token and key in self.running:
                raise ValueError('该研究请求已在执行')
            if token:
                self.running[key] = p
        reset = current.set(p)
        try:
            yield p
        finally:
            current.reset(reset)
            with self.lock:
                self.running.pop(key, None)

    def read(self, session, token, *, cancel=False):
        with self.lock:
            p = self.running.get((session, token))
            if not p:
                raise KeyError('没有正在运行的对应研究')
            if cancel:
                p.cancel.set()
            return p.public()
