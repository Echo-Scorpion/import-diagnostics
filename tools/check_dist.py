"""Inspect the built files and exercise both distributions offline in clean environments."""

import argparse
import shutil
import subprocess
import sys
import tarfile
import tomllib
import venv
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ("LICENSE", "NOTICE", "THIRD_PARTY.md")
BUILD_FILES = ("pyproject.toml", "hatch_build.py", "PACKAGE.md", *LICENSES)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def package_contents():
    pkg = ROOT / "import_diagnostics"
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    allowed = config["tool"]["hatch"]["build"]["only-include"]
    files = (*pkg.glob("*.py"), pkg / "assets/review.css", pkg / "assets/review.js")
    names = {p.relative_to(ROOT).as_posix() for p in files}
    require(set(allowed) == names, f"Check the package file list: {set(allowed) ^ names}")
    require(not any(p.is_symlink() for p in files), "Unexpected source link")
    return {name: (ROOT / name).read_bytes() for name in allowed}


def check_metadata(raw):
    metadata = BytesParser().parsebytes(raw)
    require(metadata["License-Expression"] == "Apache-2.0", "Incorrect license expression")
    require(set(metadata.get_all("License-File", [])) == set(LICENSES), "Missing license metadata")
    require("xlsx" in metadata.get_all("Provides-Extra", []), "Missing XLSX extra")


def build(destination):
    # The sdist builder can automatically include a parent VCS ignore file.
    # Stage just the permitted sources so local files cannot influence the archive.
    with TemporaryDirectory(prefix="distribution input ") as work:
        source = Path(work)
        for name, raw in package_contents().items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        for name in BUILD_FILES:
            shutil.copyfile(ROOT / name, source / name)
        # A normal checkout contains an ignore file. Exercise its exclusion.
        (source / ".gitignore").write_text("*\n", encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "build",
                "--no-isolation",
                "--outdir",
                str(destination.resolve()),
            ],
            cwd=source,
            check=True,
        )


def inspect(wheel, archive):
    """Fail if a machine-specific file, extra module or stale asset is included."""
    expected = package_contents()
    with ZipFile(wheel) as bundle:
        actual = {name: bundle.read(name) for name in bundle.namelist()}
        require(len(actual) == len(bundle.namelist()), "Duplicate wheel paths")
        info = wheel.name.split("-py3-")[0] + ".dist-info/"
        metadata = {info + f for f in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")}
        licenses = {info + "licenses/" + name: (ROOT / name).read_bytes() for name in LICENSES}
        wheel_files = expected | licenses
        require(
            set(actual) == set(wheel_files) | metadata,
            f"Unexpected wheel paths {set(actual) ^ (set(wheel_files) | metadata)}",
        )
        for name, raw in wheel_files.items():
            require(actual[name] == raw, f"Stale wheel content in {name}")
        require(b"import_diagnostics.cli:main" in actual[info + "entry_points.txt"], "Missing CLI")
        check_metadata(actual[info + "METADATA"])
    with tarfile.open(archive) as bundle:
        prefix = archive.name.removesuffix(".tar.gz") + "/"
        require(all(m.isfile() and m.name.startswith(prefix) for m in bundle), "Unexpected source path")
        actual = {m.name.removeprefix(prefix): bundle.extractfile(m).read() for m in bundle}
        require(len(actual) == len(bundle.getmembers()), "Duplicate source paths")
        expected.update({name: (ROOT / name).read_bytes() for name in BUILD_FILES})
        require(
            set(actual) == set(expected) | {"PKG-INFO"},
            f"Unexpected sdist paths {set(actual) ^ (set(expected) | {'PKG-INFO'})}",
        )
        for name, raw in expected.items():
            require(actual[name] == raw, f"Stale sdist content in {name}")
        check_metadata(actual["PKG-INFO"])
    print("Both archives match the source allowlist.", flush=True)


def exercise(artifact, wheelhouse, temporary):
    with TemporaryDirectory(prefix="installed reader ", dir=temporary) as work:
        root = Path(work).resolve()
        env = root / "fresh"
        venv.EnvBuilder(with_pip=False).create(env)
        python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        install = [
            sys.executable,
            "-I",
            "-m",
            "pip",
            "--disable-pip-version-check",
            "--python",
            str(python),
            "install",
            "--no-index",
            "--no-cache-dir",
            "--quiet",
            "--find-links",
            str(wheelhouse),
        ]
        # No ambient PYTHONPATH, editable installs, package indexes or inherited site packages.
        subprocess.run(install + [str(artifact)], cwd=root, check=True)
        shutil.copyfile(ROOT / "tools" / "installed_smoke.py", root / "smoke.py")
        for name in ("examples", "expected", "demo"):
            shutil.copytree(
                ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
            )
        cmd = [str(python), "-I", "-B", "smoke.py"]
        subprocess.run(cmd + ["core"], cwd=root, check=True)
        subprocess.run(install + [str(artifact) + "[xlsx]"], cwd=root, check=True)
        subprocess.run(cmd + ["xlsx"], cwd=root, check=True)
        print("Passed", artifact.name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--build", action="store_true", help="Build first from the explicit source allowlist."
    )
    parser.add_argument("--wheelhouse", type=Path, default=ROOT / "work/wheels")
    parser.add_argument("--temp", type=Path, help="Parent of each isolated test directory.")
    args = parser.parse_args()
    if args.build:
        build(args.dist)
    (wheel,) = args.dist.resolve().glob("import_diagnostics-*.whl")
    (source,) = args.dist.resolve().glob("import_diagnostics-*.tar.gz")
    inspect(wheel, source)
    for artifact in (wheel, source):
        exercise(artifact, args.wheelhouse.resolve(), args.temp)


if __name__ == "__main__":
    main()
