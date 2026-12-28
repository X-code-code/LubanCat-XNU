"""Check a reference [userdata] extent without opening any block device."""
import argparse
import tomllib
from pathlib import Path


def assess(capacity, logical, first, last, lba_bytes, tail=33):
    """tail reserves one GPT header plus 128 x 128-byte entries for 512 B sectors."""
    if logical != 512 or lba_bytes != logical:
        raise ValueError("this driver and layout require 512-byte logical sectors")
    if capacity <= 0 or capacity % logical or first < 34 or last < first or tail < 33:
        raise ValueError("invalid capacity, LBA extent or GPT reserve")
    needed = (last + 1 + tail) * logical
    return {
        "userdata_bytes": (last - first + 1) * logical,
        "minimum_bytes": needed,
        "margin_bytes": capacity - needed,
        "fits_extent_only": capacity >= needed,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("--capacity", type=int, required=True)
    parser.add_argument("--logical", type=int, required=True)
    args = parser.parse_args()
    if not args.board.is_file():
        parser.error("a regular board.toml file is required")
    with args.board.open("rb") as stream:
        spec = tomllib.load(stream)["userdata"]
    result = assess(args.capacity, args.logical, spec["first_lba"], spec["last_lba"], spec["lba_bytes"])
    print(result)
    raise SystemExit(0 if result["fits_extent_only"] else 1)
