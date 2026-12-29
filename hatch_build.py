"""Keep checkout and parent ignore files out of source archives."""

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class SourceFiles(BuildHookInterface):
    def initialize(self, version, build_data):
        # Hatchling automatically adds VCS files even with ignore-vcs enabled.
        # These can belong to an enclosing checkout when building an unpacked sdist.
        forced = build_data["force_include"]
        for source, destination in list(forced.items()):
            if destination in {".gitignore", ".hgignore"}:
                del forced[source]
