"""线程安全的本地事件总线与调度唤醒机制。"""
import asyncio
import threading


class EventBus:
    """桥接同步调度线程与异步 SSE 客户端连接。"""

    def __init__(self):
        self.wakeup = threading.Event()
        self._lock = threading.Lock()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []

    def trigger_wakeup(self):
        self.wakeup.set()

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=128)
        with self._lock:
            self._subscribers.append((loop, queue))
        return queue

    def unsubscribe(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue):
        with self._lock:
            self._subscribers = [
                pair for pair in self._subscribers if pair != (loop, queue)
            ]

    def publish(self, event_type: str, data: dict | None = None):
        payload = {"type": event_type, "data": data or {}}
        with self._lock:
            targets = list(self._subscribers)
        for loop, queue in targets:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._enqueue, queue, payload)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue(queue: asyncio.Queue, payload: dict):
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass
