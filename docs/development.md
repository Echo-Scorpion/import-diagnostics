# Build and verify

Use a fresh checkout and CPython 3.13 or 3.14 with `venv`, `pip` and SQLite. All paths below start at the repository root. A core checkout can run [the first example](../README.md#try-one-transfer) offline without installing the project.

## Prepare the tools

```sh
python -m venv .venv
```

Activate with `. .venv/bin/activate` on POSIX or `.\.venv\Scripts\Activate.ps1` in PowerShell. Use an empty `work/wheels` directory. Only the download needs a package index.

```sh
python -m pip download --only-binary=:all: --require-hashes -r tools/quality.txt -d work/wheels
python -m pip install --no-index --find-links work/wheels --only-binary=:all: --require-hashes -r tools/quality.txt
python tools/checks.py
```

[The lock](../tools/quality.txt) pins the test and build tools and their transitive dependencies, including openpyxl. Use a fresh wheel directory when changing versions. Verify each required platform wheel's SHA-256 against its PyPI release, update the lock and check both clean installs. Keep the Hatchling pin in [pyproject.toml](../pyproject.toml) aligned.

## Verify locally

[The runner](../tools/checks.py) checks Ruff lint and formatting, all 11 transfer answers, the 13 original packets, both unit suites, the exact README output and both package formats. To isolate a failure, run individual checks.

```sh
python verify.py
python verify.py --run python app.py
python prototype/trial.py
python -m unittest discover -s prototype -v
python -m unittest discover -s tests -v
python tools/check_dist.py --build
```

`verify.py` alone checks readability. With `--run` it compares fresh copies against [the expected JSON](../expected), including order and types, and checks that inputs were preserved. The original suite has 18 tests. The full project suite requires workbook support. Inspect skipped tests if using only the standard library.

## Inspect and install the build

[The build check](../tools/check_dist.py) stages the declared modules, viewer assets, build files, package description and license documents. It verifies that the [source build hook](../hatch_build.py) excludes VCS ignore files. It builds the wheel from the source archive and compares both with the checkout, including the license expression, `LICENSE`, `NOTICE` and `THIRD_PARTY.md`. Use `--dist work/another-build` for a separate output directory or omit `--build` to check existing artifacts. Keep one matching pair per directory.

Each artifact is installed in a separate temporary environment with no index access. [Installed checks](../tools/installed_smoke.py) exercise the package examples, CLI and API outside the source tree. They verify all 11 answers, history, DBF and the absence of workbook dependencies before installing the extra and checking XLSX.

To use the wheel in another clean environment, install it from the checkout and then try the CLI from outside the checkout.

```sh
python -m pip install --no-index --find-links work/wheels "./dist/import_diagnostics-0.1.0.dev0-py3-none-any.whl[xlsx]"
import-diagnostics demo work/installed-demo
```

## Hosted checks

[Verify imports](../.github/workflows/verify.yml) targets Ubuntu 24.04 on Python 3.13 and 3.14. It runs on pushes to `main`, pull requests and manual dispatch, with a public-repository guard on the job. A skipped job supplies no test evidence. The workflow has read-only contents access and no publishing step.

## Optional checks

The [browser check](../tools/browser_qa.py) requires Playwright and an existing Chromium-compatible browser in a separate test environment. Use `--executable` for a browser path or `--channel msedge` for installed Edge. Generate the walkthrough once in an unused destination.

```sh
python -m demo.showcase work/walkthrough
python tools/browser_qa.py --channel msedge --screenshots work/qa --showcase work/walkthrough/index.html
python tools/measure_scale.py --rows 2000 --trials 1 --mode both
```

The [generated transfer workload](../tools/measure_scale.py) compares output digests against an independently calculated answer. The two modes exercise memory and SQLite staging on the same input. It measures a specific compact operation and a detail lookup. It establishes no performance guarantee for full reports, workbooks or other systems.
