"""Windows launcher: only the process registered by this copy can be stopped."""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(port, route, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/" + route,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with CLIENT.open(req, timeout=3) as res:
        return json.load(res)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("action", choices=["start", "stop", "check"])
    a.add_argument("--port", type=int)
    a.add_argument("--workspace", type=Path, default=ROOT / "workspace")
    a.add_argument("--open", action="store_true")
    a.add_argument("--no-open", action="store_true", help="适用于自动化启动测试")
    args = a.parse_args()
    base = args.workspace.resolve()
    control = base / "instance.json"
    if args.action == "check":
        import numpy, scipy, sqlite3, jsonschema, psutil

        print(
            "Python",
            sys.version.split()[0],
            "NumPy",
            numpy.__version__,
            "SciPy",
            scipy.__version__,
            "SQLite",
            sqlite3.sqlite_version,
        )
        print("可用内存 GiB", round(psutil.virtual_memory().available / 2**30, 2))
        print("源包索引", (ROOT / "handoff/SHA256_manifest.json").is_file())
        return
    info = (
        json.loads(control.read_text(encoding="utf-8")) if control.is_file() else None
    )
    if info and info["root"] != str(ROOT):
        info = None
    if args.action == "stop":
        if not info:
            print("当前目录没有登记的服务进程。")
            return
        try:
            request(info["port"], "system/stop", {"key": info["key"]})
        except urllib.error.URLError as e:
            raise SystemExit("无法连接当前实例：" + str(e))
        for _ in range(70):
            if not control.exists():
                break
            time.sleep(0.15)
        if control.exists():
            raise SystemExit("停止超时，请查看服务日志")
        print("NODSIM 已停止。")
        return
    port = args.port or (info["port"] if info else 8831)
    if args.port is None and not info:
        for candidate in range(8831, 8851):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                try:
                    probe.bind(("127.0.0.1", candidate))
                except OSError:
                    continue
            port = candidate
            break
        else:
            raise SystemExit("8831 至 8850 已占用，请用 --port 指定本机空闲端口。")
    url = f"http://127.0.0.1:{port}/"
    try:
        health = request(port, "health")
        alive = health["system"] == "NODSIM"
    except (OSError, ValueError, KeyError):
        alive = False
    if alive and (not info or info["port"] != port):
        raise SystemExit("端口已由另一工作目录占用，使用 --port 另选端口。")
    if info and info["port"] != port:
        try:
            other = request(info["port"], "health")["system"] == "NODSIM"
        except (OSError, ValueError, KeyError):
            other = False
        if other:
            raise SystemExit("这个工作目录已经在另一个端口运行。")
    if alive and health.get("integration_revision") != "V2.0-RC":
        # Only the instance registered by this exact root and workspace may be restarted.
        try:
            request(port, "system/stop", {"key": info["key"]})
        except (OSError, ValueError, KeyError) as error:
            raise SystemExit("该端口仍由旧版工作区占用，请先关闭该实例。") from error
        for _ in range(70):
            if not control.exists():
                break
            time.sleep(.15)
        else:
            raise SystemExit("旧版实例尚未退出，请查看工作区日志。")
        alive = False
    if not alive:
        base.mkdir(parents=True, exist_ok=True)
        log = base / "server.log"
        with log.open("ab") as stream:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    "-u",
                    "-m",
                    "server.app",
                    "--port",
                    str(port),
                    "--workspace",
                    str(base),
                ],
                cwd=ROOT,
                # System Python needs the same local core path as the bundled runtime.
                env={**os.environ, "PYTHONPATH": str(ROOT / "core/seismic_nodsim/src")},
                stdout=stream,
                stderr=stream,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        for _ in range(90):
            try:
                if request(port, "health")["status"] == "ok":
                    break
            except (OSError, ValueError, KeyError):
                pass
            if proc.poll() is not None:
                raise SystemExit("启动失败，请查看 " + str(log))
            time.sleep(0.25)
        else:
            raise SystemExit("启动超时，请查看 " + str(log))
    health = request(port, "health")
    engines = health.get("core_engines", {})
    if (health.get("integration_revision") != "V2.0-RC" or health.get("workspace") != str(base)
            or health.get("project_root") != str(ROOT)
            or engines.get("seismic_nodsim.s03_future", {}).get("availability") != "runnable_verified"):
        raise SystemExit("实例身份或新核心能力未通过检查，请核对工作区、端口和 Python 运行环境。")
    print("NODSIM 已启动 " + url)
    print(f"V2.0-RC · Python {health['python']} · 工作区 {base}")
    for key, engine in engines.items():
        print(f"{key} · {engine['version']} · {engine['availability']}")
    if args.open and not args.no_open:
        webbrowser.open(url)


if __name__ == "__main__":
    main()
