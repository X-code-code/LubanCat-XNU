"""Self-contained synthetic ext4 offline shrink rehearsal toolkit.

Strictly creates synthetic regular image files inside a dedicated working directory.
Never accepts arbitrary external images, loop devices, mounts, or physical block devices.
"""

from .core import (
    DEFAULT_BLOCK_SIZE,
    DEFAULT_ORIG_MIB,
    DEFAULT_TARGET_MIB,
    RehearsalError,
    TruncationPreconditions,
    decode_e2fsck_rc,
    parse_dumpe2fs_header,
    parse_resize2fs_min_blocks,
    run_rehearsal,
    safe_resolve_under,
    truncate_copy_safely,
    validate_rehearsal_params,
)

__all__ = [
    "DEFAULT_BLOCK_SIZE",
    "DEFAULT_ORIG_MIB",
    "DEFAULT_TARGET_MIB",
    "RehearsalError",
    "TruncationPreconditions",
    "decode_e2fsck_rc",
    "parse_dumpe2fs_header",
    "parse_resize2fs_min_blocks",
    "run_rehearsal",
    "safe_resolve_under",
    "truncate_copy_safely",
    "validate_rehearsal_params",
]
