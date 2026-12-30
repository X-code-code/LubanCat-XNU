"""Read-only offline analysis toolkit for XNU and macOS ARM64 compatibility research.

All functions open files strictly read-only ("rb" / "r") and never modify binaries,
signatures, entitlements, or security enforcement state.
"""

from .macho_audit import (
    MachOParseError,
    inspect_macho_bytes,
    inspect_macho_file,
    scan_directory,
)
from .osx_contract import (
    DEFAULT_ALLOWED_CLI_DYLIBS,
    KEY_MACOS_TOKENS,
    audit_osx_master_tokens,
    check_darwin_cli_contract,
    scan_osx_conditional_risks,
)
from .xnu_config_diff import (
    build_compatibility_report,
    diff_master_config_tokens,
    render_compatibility_markdown,
    scan_xnu_target_macros,
)

__all__ = [
    "MachOParseError",
    "DEFAULT_ALLOWED_CLI_DYLIBS",
    "KEY_MACOS_TOKENS",
    "inspect_macho_bytes",
    "inspect_macho_file",
    "scan_directory",
    "scan_xnu_target_macros",
    "diff_master_config_tokens",
    "build_compatibility_report",
    "render_compatibility_markdown",
    "check_darwin_cli_contract",
    "audit_osx_master_tokens",
    "scan_osx_conditional_risks",
]
