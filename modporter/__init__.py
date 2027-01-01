"""mc-mod-porter: a migration assistant for porting Minecraft mods between versions.

See the top-level README.md for what this tool does and does not do.
"""

__version__ = "0.2.0"


class ModPorterError(Exception):
    """Base for every failure with a message meant for the user (no traceback)."""
