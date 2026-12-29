# Sources and third-party notices

The Python modules, review HTML, CSS, JavaScript and inline icons are project sources. The examples and tests use synthetic data. The [screenshot](https://github.com/Echo-Scorpion/import-diagnostics/blob/main/docs/transfer-review.png) shows the project's own offline viewer with the first CSV example. The wheel and source distribution contain no vendored third-party libraries, fonts or datasets.

## Runtime

CSV, dBASE III, SQLite staging and the review viewer use the Python standard library or browser features. Python and SQLite come from the host installation.

The optional `xlsx` extra installs dependencies separately. The tested versions are listed here. Keep their notices with those packages when redistributing them.

| Dependency | Source and license information |
| --- | --- |
| [openpyxl 3.1.5](https://pypi.org/project/openpyxl/3.1.5/) | MIT. The upstream wheel includes `LICENCE.rst`. |
| [et-xmlfile 2.0.0](https://pypi.org/project/et-xmlfile/2.0.0/) | MIT. Its wheel also contains `LICENCE.python` for code derived from the Python standard library, `LICENCE.rst` and `AUTHORS.txt`. |

## Development only

The [tool lock](https://github.com/Echo-Scorpion/import-diagnostics/blob/main/tools/quality.txt) records PyPI wheel hashes for Build, Hatchling, Ruff, the workbook dependencies and all required transitive packages on Python 3.13 and 3.14. Optional browser checks use a separately installed Playwright and browser. CI uses the official [checkout](https://github.com/actions/checkout) and [setup-python](https://github.com/actions/setup-python) actions. These tools retain their upstream licenses and are not shipped in the package.

The project license is the [Apache Software Foundation's unmodified Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0.txt). Project attribution is in `NOTICE`.
