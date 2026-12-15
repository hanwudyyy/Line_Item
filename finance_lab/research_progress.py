"""Single-process research progress. No questions, keys or results in polling responses."""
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

    def public(self):
        return dict(stage=self.stage, completed=self.completed, total=self.total, cancelling=self.cancel.is_set())


current: ContextVar[Progress | None] = ContextVar('research_progress', default=None)


def checkpoint(stage: str = ''):
    p = current.get()
    if p:
        if p.cancel.is_set():
            raise Cancelled()
        if stage:
            p.stage = stage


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
