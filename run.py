"""合形排样 · HexingNest — single-node loopback launcher."""

import argparse
from contextlib import contextmanager
import importlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sys
from threading import Thread

sys.dont_write_bytecode = True

from hexing_web.settings import Settings


def dependencies():
    names = ("fastapi", "uvicorn", "shapely", "numpy", "highspy", "ezdxf", "reportlab",
             "PIL", "psutil", "websockets", "multipart")
    missing = []
    for name in names:
        try:
            importlib.import_module(name)
        except (ImportError, OSError) as exc:
            missing.append(f"{name}: {exc}")
    if missing:
        raise RuntimeError("请检查 Python 依赖：" + "；".join(missing))
    return names


def check(settings):
    names = dependencies()
    from hexing_web import __version__
    from hexing_web.settings import ROOT
    from nesting.examples import elbow
    from nesting.solver import solve
    from nesting.validation import validate

    print("HexingNest", __version__, "Python", sys.version.split()[0])
    print("依赖通过：", ", ".join(names))
    worker = Path(sys.executable) if getattr(sys, "frozen", False) else ROOT / "main.py"
    for path in (worker, settings.web_dir / "index.html"):
        if not path.is_file():
            raise FileNotFoundError(f"缺少文件：{path}")
    print(f"入口通过：{worker.name}, web/index.html")
    project, _ = elbow()
    plan = solve(project)
    errors = validate(project, plan)
    if errors or plan.unplaced or len(plan.placements) != 2:
        raise RuntimeError("双 L 形排样校验失败：" + "；".join(errors[:3]))
    print("自检通过：双 L 形已排 2/2 件，几何校验 0 错误。")


@contextmanager
def instance_lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "node.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"1")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此数据目录已有运行中的工作台，请勿重复启动。") from exc
        yield


def open_when_ready(url):
    from time import sleep
    from urllib.request import build_opener, ProxyHandler
    import webbrowser

    client = build_opener(ProxyHandler({}))
    for _ in range(120):
        try:
            with client.open(url + "api/v1/health/live", timeout=1) as res:
                if res.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            pass
        sleep(0.25)
    logging.warning("工作台未就绪，未自动打开浏览器。")


def tray_closed():
    # HexingNest.exe owns the other end. Its EOF is the only shutdown command.
    if os.name == "nt":
        import ctypes
        import msvcrt
        pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        return not ctypes.windll.kernel32.PeekNamedPipe(pipe, None, 0, None, None, None)
    import select
    return bool(select.select([sys.stdin], [], [], 0)[0]) and not os.read(sys.stdin.fileno(), 1)


def serve(settings, tray, auto_open):
    import uvicorn
    from hexing_web.app import create_app

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started and tray:
                print("HEXING_LISTENING", flush=True)

        async def on_tick(self, counter):
            if tray and counter % 5 == 0 and tray_closed():
                return True
            return await super().on_tick(counter)

    with instance_lock(settings.data), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(("127.0.0.1", settings.port))
        except OSError as exc:
            raise RuntimeError(f"本机端口 {settings.port} 不可用，请关闭旧工作台或更换端口。") from exc
        logs = settings.data / "logs"
        logs.mkdir(exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                            handlers=[logging.StreamHandler(),
                                      RotatingFileHandler(logs / "app.log", maxBytes=2_000_000,
                                                          backupCount=4, encoding="utf-8")])
        url = f"http://{settings.host}:{settings.port}/"
        if not tray:
            print(f"合形排样 · HexingNest  {url}\n数据目录：{settings.data}\n按 Ctrl+C 关闭。", flush=True)
        config = uvicorn.Config(create_app(settings), host=settings.host, port=settings.port,
                                access_log=False, log_config=None, proxy_headers=False,
                                timeout_graceful_shutdown=15)
        if auto_open:
            Thread(target=open_when_ready, args=(url,), daemon=True).start()
        server = Server(config)
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            if not server.started:
                raise
        if not server.started:
            raise RuntimeError("服务未完成初始化，请查看日志。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="合形排样 · HexingNest 本地工作台")
    parser.add_argument("--host", default=Settings.host, choices=("127.0.0.1", "localhost"))
    parser.add_argument("--port", type=int, default=Settings.port)
    parser.add_argument("--data", type=Path, default=Settings.data)
    parser.add_argument("--open", action="store_true", help="服务就绪后打开浏览器")
    parser.add_argument("--tray", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("command", nargs="?", choices=("check",), help="检查依赖和排样内核")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口须在 1–65535 之间。")
    settings = Settings(data=args.data.resolve(), host=args.host, port=args.port)
    if args.command == "check":
        return check(settings)
    dependencies()
    serve(settings, args.tray, args.open)


if __name__ == "__main__":
    # In the portable build the same executable serves HTTP and runs solver jobs.
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) == 3 and sys.argv[1] == "--compute":
        from nesting.worker import run_job
        sys.exit(run_job(sys.argv[2]))
    try:
        main()
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr, flush=True)
        sys.exit(1)
