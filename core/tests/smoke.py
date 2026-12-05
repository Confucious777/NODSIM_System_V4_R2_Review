"""Run the eight formal request fixtures as independent workers and retain checked results."""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def execute(command, expected):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-m", "core.cli", *command],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=900,
    )
    if result.returncode != expected:
        raise RuntimeError(f"{command} returned {result.returncode}: {result.stdout} {result.stderr}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="fresh directory under core/tests")
    output = parser.parse_args().out.resolve()
    if output == TESTS or not output.is_relative_to(TESTS):
        parser.error("Choose a new directory under core/tests")
    if output.exists() and any(output.iterdir()):
        parser.error("Choose a fresh evidence directory")
    output.mkdir(parents=True, exist_ok=True)
    schemas = ROOT / "handoff/02_接口"
    request_schema = Draft202012Validator(read(schemas / "job_request.schema.json"))
    manifest_schema = Draft202012Validator(read(schemas / "result_manifest.schema.json"))
    caps = json.loads(execute(["capabilities", "--json"], 0).stdout)
    (output / "capabilities.json").write_text(
        json.dumps(caps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "adapter_version": "1.0.0",
        "runs": [],
    }
    for request_file in sorted((TESTS / "requests").glob("*.json")):
        req = read(request_file)
        request_schema.validate(req)
        folder = output / request_file.stem
        expected = 3 if request_file.stem == "blocked_field" else 0
        proc = execute(["run", "--request", str(request_file), "--out", str(folder)], expected)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        (output / (request_file.stem + ".jsonl")).write_text(proc.stdout, encoding="utf-8")
        manifest_path = folder / "result_manifest.json"
        manifest = read(manifest_path)
        manifest_schema.validate(manifest)
        if manifest["status"] != ("blocked" if expected else "succeeded"):
            raise AssertionError(manifest)
        for item in manifest["artifacts"]:
            path = (folder / item["relative_path"]).resolve(strict=True)
            if (
                not path.is_relative_to(folder)
                or digest(path) != item["sha256"]
                or path.stat().st_size != item["size_bytes"]
            ):
                raise AssertionError(item["relative_path"])
        report["runs"].append(
            {
                "operation": req["operation"],
                "engine_id": req["engine_id"],
                "config": req["config"],
                "status": manifest["status"],
                "exit_code": proc.returncode,
                "request_file": request_file.name,
                "request_file_sha256": digest(request_file),
                "manifest": manifest_path.relative_to(output).as_posix(),
                "manifest_sha256": digest(manifest_path),
                "artifact_count": len(manifest["artifacts"]),
                "schema_and_sha256_verified": True,
                "events": len(events),
                "metrics": manifest["metrics"],
                "blockers": manifest["blockers"],
            }
        )
    (output / "smoke_summary.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f'Validated {len(report["runs"])} result manifests in {output}')


if __name__ == "__main__":
    main()
