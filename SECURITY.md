# Security

## Report privately

Use [Report a vulnerability](https://github.com/Echo-Scorpion/import-diagnostics/security/advisories/new) on GitHub to send a private repository advisory to the maintainers. See [GitHub's private reporting instructions](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately). If the form is unavailable, open an issue asking only for private reporting to be enabled. Keep details out of public issues, comments and pull requests.

Include the affected commit, Python version, platform, input format, impact and minimal steps using synthetic data. Remove names, account details, absolute paths, credentials and real exports. This project is in development. Reports against the current `main` branch are most useful. No supported release series or response time is promised.

## Handle exports and reviews carefully

- Process trusted files in a local directory with suitable access controls. A workbook size check is not a sandbox. Parser memory can exceed the selected grid size.
- Treat HTML, JSON, temporary files and corrections like the source data. They can contain original fields and notes. Keep them out of public bug reports.
- Open only trusted HTML. Verify a locally produced bundle with `python -m import_diagnostics check-review DIRECTORY` before relying on its history. The checks detect inconsistencies but cannot authenticate the author, prove completeness of an export or establish that HTML from another party is safe.
- Inspect completeness, current findings and earlier unverified findings before making any operational decision.
