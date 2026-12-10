"""Host the local authenticated JSON/SSE engine for the macOS desktop application."""
import argparse
import json
import os
import signal
import socket
import sys
from pathlib import Path
from threading import Event, Thread


def _watch_application():
    if not os.read(0, 1):
        os.kill(os.getpid(), signal.SIGTERM)


def _publish(path: Path, value: str):
    pending = path.with_suffix(".tmp")
    pending.write_text(value, encoding="utf-8")
    pending.replace(path)
    print(value, flush=True)


def _serve_engine(root: Path, ready: Path):
    import uvicorn

    from .__main__ import run_scheduler
    from .api import create_api_app
    from .events import EventBus

    token = os.environ.get("ETFLAB_API_TOKEN", "")
    if len(token) < 16:
        print("缺少有效的 ETFLAB_API_TOKEN，拒绝启动本地引擎", file=sys.stderr, flush=True)
        sys.exit(2)

    bus = EventBus()
    stopped = Event()
    scheduler_ready = Event()
    scheduler_error: list[BaseException] = []

    def scheduler_worker():
        try:
            run_scheduler(root, ready=scheduler_ready.set, stopped=stopped,
                          wakeup=bus.wakeup, on_event=bus.publish)
        except BaseException as exc:
            scheduler_error.append(exc)
            scheduler_ready.set()

    thread = Thread(target=scheduler_worker, name="etflab-scheduler", daemon=True)
    thread.start()
    if not scheduler_ready.wait(timeout=15):
        stopped.set()
        bus.wakeup.set()
        thread.join(timeout=3)
        raise RuntimeError("调度线程初始化超时")
    if scheduler_error:
        raise scheduler_error[0]

    class EngineServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                payload = json.dumps({
                    "port": listener.getsockname()[1],
                    "pid": os.getpid(),
                })
                _publish(ready, payload)

    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            app = create_api_app(root, token=token, bus=bus, stopped=stopped,
                                 scheduler_thread=thread, scheduler_error=scheduler_error)
            config = uvicorn.Config(app, host="127.0.0.1", workers=1,
                                    log_level="info", timeout_graceful_shutdown=5)
            EngineServer(config).run(sockets=[listener])
    finally:
        stopped.set()
        bus.wakeup.set()
        thread.join(timeout=8)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("engine",))
    parser.add_argument("root", type=Path)
    parser.add_argument("ready", type=Path)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    Thread(target=_watch_application, daemon=True).start()
    _serve_engine(args.root, args.ready)


if __name__ == "__main__":
    main()
