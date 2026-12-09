"""Test a Git snapshot and package its source and component wheels in a version directory."""
import argparse
from email.parser import BytesParser
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def run_tests(source, script, env):
    run = subprocess.run([sys.executable, "-B", "tools/" + script], cwd=source, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    print(run.stdout, flush=True)
    run.check_returncode()
    count = re.search(r"^Ran (\d+) tests? in ", run.stdout, re.M)
    if not count or int(count[1]) == 0:
        raise ValueError(f"No test count reported by {script}")
    return int(count[1])


def package(output, ref):
    if output.exists():
        raise ValueError(f"Version directory already exists: {output}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", output.name):
        raise ValueError("Use a version label as the output directory name")
    commit = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               SOURCE_DATE_EPOCH=git("show", "-s", "--format=%ct", commit))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        stage, source = work / "release", work / "source"
        wheels = stage / "wheels"
        wheels.mkdir(parents=True)
        archive = stage / f"evennia-llm-stack-{output.name}-source.zip"
        git("archive", "--format=zip", f"--output={archive}", commit)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(source)
        projects = sorted((source / "components").glob("*/pyproject.toml"))
        if not projects:
            raise ValueError("No Stack component projects in the selected commit")
        counts = {s: run_tests(source, s, env) for s in ("test_stack.py", "test_installer.py")}
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--disable-pip-version-check",
                        "--no-index", "--no-deps", "--no-build-isolation", "--wheel-dir", str(wheels),
                        *(str(p.parent) for p in projects)], cwd=source, env=env, check=True)
        expected = {}
        for project in projects:
            meta = tomllib.loads(project.read_text(encoding="utf-8"))["project"]
            expected[meta["name"]] = meta["version"]
        built = {}
        for path in sorted(wheels.glob("*.whl")):
            with zipfile.ZipFile(path) as wheel:
                metadata, = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA")]
                record = BytesParser().parsebytes(wheel.read(metadata), headersonly=True)
                name = record["Name"]
                license_text = wheel.read(metadata.rsplit("/", 1)[0] + "/licenses/LICENSE")
                if name in built or record["License-Expression"] != "MIT" or license_text != (source / "LICENSE").read_bytes():
                    raise ValueError(f"Unexpected component or license in {path.name}")
                built[name] = record["Version"]
        if built != expected:
            raise ValueError("Built wheels differ from component metadata")
        report = {"label": output.name, "commit": commit, "tests": counts, "components": built,
                  "python": sys.version.split()[0],
                  "environment": {name: version(name) for name in ("evennia", "django", "pip", "setuptools", "wheel")}}
        (stage / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        lines = []
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                lines.append(f"{digest}  {path.relative_to(stage).as_posix()}")
        (stage / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")
        stage.rename(output)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="Git commit, tag or branch to package")
    parser.add_argument("--output", type=Path, required=True, help="New version directory")
    args = parser.parse_args()
    package(args.output.resolve(), args.ref)
