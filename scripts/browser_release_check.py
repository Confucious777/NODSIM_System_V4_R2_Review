"""Run the browser acceptance suite against a temporary in-process copy of the real v1 server."""

import argparse
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.app import Application, Handler, LocalServer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("args", nargs=argparse.REMAINDER)
    opts = parser.parse_args()
    runargs = [a for a in opts.args if a != "--"] or ["--jobs"]
    with tempfile.TemporaryDirectory(
        prefix="nodsim-browser-check-"
    ) as name, LocalServer(("127.0.0.1", 0), Handler) as server:
        app = Application(Path(name))
        server.app = app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        print("QA isolated origin:", origin, flush=True)
        try:
            proc = subprocess.run(
                ["node", str(ROOT / "qa/run.mjs"), *runargs],
                cwd=ROOT,
                env={**os.environ, "NODSIM_QA_BASE": origin},
                timeout=420,
            )
            if proc.returncode:
                raise SystemExit(proc.returncode)
        finally:
            server.shutdown()
            thread.join(5)
            app.close()


if __name__ == "__main__":
    main()
