#!/usr/bin/env python3
"""Unit tests for append_restore_trustcache.py (lossless v1 -> v2 container append)."""
import hashlib
import pathlib
import struct
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/remote"))
import append_restore_trustcache as art  # noqa: E402


def _der_len(n: int) -> bytes:
    if n < 128:
        return bytes((n,))
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes((0x80 | len(b),)) + b


def _der_tlv(tag: int, val: bytes) -> bytes:
    return bytes((tag,)) + _der_len(len(val)) + val


def _make_im4p(kind: bytes, payload: bytes) -> bytes:
    body = _der_tlv(0x16, b"IM4P") + _der_tlv(0x16, kind) + _der_tlv(0x16, b"0") + _der_tlv(0x04, payload)
    return _der_tlv(0x30, body)


def _make_v2_module(uuid_b: bytes, hashes: list[bytes]) -> bytes:
    return struct.pack("<I16sI", 2, uuid_b, len(hashes)) + b"".join(h + bytes((2, 0, 0, 0)) for h in sorted(hashes))


def _make_v1_payload(uuid_b: bytes, hashes: list[bytes], hash_type: int = 2, flags: int = 0) -> bytes:
    return struct.pack("<I16sI", 1, uuid_b, len(hashes)) + b"".join(h + bytes((hash_type, flags)) for h in hashes)


class AppendRestoreTrustCacheTest(unittest.TestCase):
    def test_append_preserves_modules_and_upgrades_v1(self):
        m0 = _make_v2_module(b"\x11" * 16, [b"\x01" * 20, b"\x02" * 20])
        m1 = _make_v2_module(b"\x22" * 16, [b"\x03" * 20])
        orig_bundle = art.build_bundle([m0, m1])

        h_a, h_b = b"\x0a" * 20, b"\x0b" * 20
        v1 = _make_v1_payload(b"\x33" * 16, [h_a, h_b], hash_type=2, flags=0)
        im4p = _make_im4p(b"rtsc", v1)

        out, meta = art.append_restore_trustcache(orig_bundle, im4p)
        mods = art.parse_bundle(out)
        self.assertEqual(len(mods), 3)
        self.assertEqual(mods[0], m0)
        self.assertEqual(mods[1], m1)
        self.assertEqual(mods[2][:24], struct.pack("<I16sI", 2, b"\x33" * 16, 2))
        self.assertEqual(mods[2][24:48], h_a + bytes((2, 0, 0, 0)))
        self.assertEqual(mods[2][48:72], h_b + bytes((2, 0, 0, 0)))
        self.assertEqual(meta["entries"], [2, 1, 2])
        self.assertEqual(meta["source_payload_sha256"], hashlib.sha256(v1).hexdigest())

    def test_rejects_unsorted_or_wrong_type(self):
        m0 = _make_v2_module(b"\x11" * 16, [b"\x01" * 20])
        orig_bundle = art.build_bundle([m0])
        # Unsorted
        bad_unsorted = _make_im4p(b"rtsc", _make_v1_payload(b"\x33" * 16, [b"\x0b" * 20, b"\x0a" * 20]))
        with self.assertRaisesRegex(ValueError, "ascending"):
            art.append_restore_trustcache(orig_bundle, bad_unsorted)
        # Wrong IM4P kind
        bad_kind = _make_im4p(b"trst", _make_v1_payload(b"\x33" * 16, [b"\x0a" * 20]))
        with self.assertRaisesRegex(ValueError, "rtsc"):
            art.append_restore_trustcache(orig_bundle, bad_kind)
        # Invalid hash_type
        bad_ht = _make_im4p(b"rtsc", _make_v1_payload(b"\x33" * 16, [b"\x0a" * 20], hash_type=9))
        with self.assertRaisesRegex(ValueError, "hash_type"):
            art.append_restore_trustcache(orig_bundle, bad_ht)
        # v2 rejected as v1 input
        bad_ver = _make_im4p(b"rtsc", _make_v2_module(b"\x33" * 16, [b"\x0a" * 20]))
        with self.assertRaisesRegex(ValueError, "version 1"):
            art.append_restore_trustcache(orig_bundle, bad_ver)


if __name__ == "__main__":
    unittest.main()
