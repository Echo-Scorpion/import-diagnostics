# Contributing to Import Diagnostics

Start with [the hinge transfer](README.md#try-one-transfer). A useful bug report shows what the reviewer should be able to find, which source rows support it and where the current result goes wrong.

- Use a minimal synthetic packet. Replace identifying values, filenames and paths. Avoid actual exports, private reports, logs and screenshots containing customer information.
- For vulnerabilities use [private reporting](SECURITY.md). Follow the [community guidelines](CODE_OF_CONDUCT.md) in issues, reviews and code.
- For a new rule, add a small failing case and explain the expected decision by hand. Include a neighboring valid case. Keep text identifiers intact, preserve every contributor and distinguish blank, invalid, missing and zero values.
- Keep table reading independent of business rules. Document changes to the [transfer contract](SPEC.md), [report format](docs/format.md) or correction semantics. Consider previously saved reports when changing a policy.
- Keep changes focused. The repository ignores unknown paths by default. Review new files and add narrow patterns to `.gitignore` as needed. Update the build file list for new packaged modules and inspect both distributions.

Follow the [setup and checks](docs/development.md). Run `python tools/checks.py` in a clean environment. In your pull request describe the user-visible change, expected evidence, commands run and any checks you could not run. Do not commit generated reviews or build artifacts.

Submit only material you have the right to contribute under [Apache-2.0](LICENSE). Identify third-party sources, licenses and required notices.
