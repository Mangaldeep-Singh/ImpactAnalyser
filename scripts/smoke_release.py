"""Build distribution archives and smoke-test an isolated installed wheel."""

import argparse
import json
import os
import subprocess
import sys
import tarfile
import venv
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark_history import git

ROOT = Path(__file__).resolve().parents[1]


def run(arguments, cwd: Path, env: dict[str, str]) -> str:
    process = subprocess.run(
        list(map(str, arguments)), cwd=cwd, env=env, capture_output=True, text=True, check=False,
        encoding="utf-8", errors="replace",
    )
    if process.returncode:
        raise RuntimeError(
            f"Command failed with {process.returncode} ({arguments[1:4]}): "
            f"{(process.stderr or process.stdout).strip()[-1500:]}"
        )
    return process.stdout.strip()


def smoke(artifacts: Path, scratch: Path, expected_tag: str | None) -> None:
    env = {
        name: value for name, value in os.environ.items()
        if name not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}
    }
    run([sys.executable, "-m", "build", "--no-isolation", "--outdir", artifacts], ROOT, env)
    wheel, = artifacts.glob("impactanalyser-*.whl")
    sdist, = artifacts.glob("impactanalyser-*.tar.gz")
    print(f"wheel={wheel.name} ({wheel.stat().st_size} bytes)")
    print(f"sdist={sdist.name} ({sdist.stat().st_size} bytes)")
    with zipfile.ZipFile(wheel) as archive:
        files = archive.namelist()
        metadata = archive.read(next(name for name in files if name.endswith("/METADATA")))
        assert "impactanalyser/ui/dashboard.py" in files
        assert not any("/.git/" in name or name.startswith(".agents/") for name in files)
    version = next(line.split(": ", 1)[1] for line in metadata.decode().splitlines()
                   if line.startswith("Version: "))
    if expected_tag is not None and expected_tag != f"v{version}":
        raise ValueError(f"Tag {expected_tag} differs from wheel version {version}")
    with tarfile.open(sdist) as archive:
        names = archive.getnames()
        assert any(name.endswith("/pyproject.toml") for name in names)
        assert not any("/.agents/" in name or "/test-logs/" in name for name in names)

    environment = scratch / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    bin_dir = environment / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    command = bin_dir / ("impactanalyser.exe" if os.name == "nt" else "impactanalyser")
    run([python, "-m", "pip", "--isolated", "install", f"{wheel}[dashboard]", "httpx2>=2,<3"],
        scratch, env)
    run([python, "-m", "pip", "check"], scratch, env)
    print("fresh-wheel installation and pip check passed")

    repo = scratch / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / "schema.sql").write_text("CREATE TABLE public.customer (id int);", encoding="utf-8")
    (repo / "app.py").write_text(
        "def helper(value): return value\ndef serve(value): return helper(value)\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Package fixture")
    env.update(IMPACTANALYSER_REPOSITORY_ROOT=str(repo),
               IMPACTANALYSER_STORE_DIR=str(scratch / "reports"))

    def cli(*args):
        return run([command, *args], scratch, env)

    assert cli("version-info") == f"ImpactAnalyser {version}"
    print(f"version-info=ImpactAnalyser {version}")
    assert len(json.loads(cli("scan", repo, "--format", "json"))["files"]) == 2
    print("scan=2 source files")
    profile = json.loads(cli("profile", repo, "--format", "json"))
    assert {row["key"] for row in profile["supported_languages"]} == {"python", "postgresql"}
    print("profile=postgresql,python")
    callers = json.loads(cli("callers", "helper", "--repo", repo, "--format", "json"))
    assert len(callers["direct_calls"]) == 1
    print("callers=1 direct")
    comparison = cli("history", "compare", "HEAD", "--base", "HEAD",
                     "--repo", repo, "--format", "json")
    assert not json.loads(comparison)["findings"]
    report = scratch / "comparison.json"
    report.write_text(comparison, encoding="utf-8")
    decision = json.loads(cli("ci", "gate", report, "--sarif-output", scratch / "result.sarif"))
    assert decision["passed"]
    print("history compare=0 findings; ci gate=pass; SARIF generated")
    code = """
import sys
from pathlib import Path
from starlette.testclient import TestClient
from streamlit.testing.v1 import AppTest
import impactanalyser
from impactanalyser.api.app import create_app
from impactanalyser.ui import dashboard

assert Path(impactanalyser.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert TestClient(create_app()).get('/v1/health').status_code == 200
ui = AppTest.from_file(dashboard.__file__, default_timeout=70).run()
assert not ui.exception and not ui.error
print('FastAPI health=200; Streamlit import and render=pass')
"""
    print(run([python, "-c", code], repo, env))


if __name__ == "__main__":
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--artifact-dir", type=Path)
    arguments.add_argument("--tag")
    options = arguments.parse_args()
    with TemporaryDirectory(prefix="impactanalyser-release-") as directory:
        scratch = Path(directory).resolve()
        artifact_dir = options.artifact_dir.resolve() if options.artifact_dir else scratch / "dist"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        if any(artifact_dir.iterdir()):
            raise ValueError("Use an empty artifact directory")
        smoke(artifact_dir, scratch, options.tag)
    print("isolated virtual environment removed")
