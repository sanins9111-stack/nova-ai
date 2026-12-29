"""Single-worker task queue; keeps model-heavy operations serialized."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, TypeVar

T = TypeVar("T")


class TaskManager:
    def __init__(self, max_workers: int = 1) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="nova-task")

    def submit(self, function: Callable[..., T], *args, **kwargs) -> Future[T]:
        return self._executor.submit(function, *args, **kwargs)

    def run(self, function: Callable[..., T], *args, **kwargs) -> T:
        return self.submit(function, *args, **kwargs).result()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)
