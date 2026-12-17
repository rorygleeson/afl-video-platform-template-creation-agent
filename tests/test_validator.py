import json
import unittest
from agent.validator import parse_verdict, read_png, MAX_IMAGE_BYTES, PNG_SIGNATURE
import hashlib


def response(value, stop="end_turn"):
    return {"stopReason": stop, "output": {"message": {"content": [{"text": json.dumps(value)}]}}}


class ValidationTests(unittest.TestCase):
    def test_parse_pass_and_fail(self):
        good = {"verdict": "PASS", "issues": [], "correction_instructions": ""}
        bad = {"verdict": "FAIL", "issues": ["Opponent changed"], "correction_instructions": "Preserve opponent"}
        self.assertEqual(parse_verdict(response(good)), good)
        self.assertEqual(parse_verdict(response(bad)), bad)

    def test_schema_rejects_contradictory_and_truncated_output(self):
        for val in [
            {"verdict": "PASS", "issues": ["Wrong jersey"], "correction_instructions": ""},
            {"verdict": "FAIL", "issues": [], "correction_instructions": ""},
            {"verdict": "NEEDS_REVIEW", "issues": [], "correction_instructions": ""},
            {"verdict": "YES", "issues": [], "correction_instructions": ""},
        ]:
            with self.assertRaises(ValueError):
                parse_verdict(response(val))
        with self.assertRaises(ValueError):
            parse_verdict(response({"verdict": "PASS", "issues": [], "correction_instructions": ""}, "max_tokens"))

    def test_read_png_refuses_wrong_hash_or_oversize(self):
        data = PNG_SIGNATURE + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x01"*2
        class Store:
            def read(self, key, version):
                return data
        pointer = {"key": "a/b.png", "version_id": "v1", "sha256": hashlib.sha256(data).hexdigest()}
        self.assertEqual(read_png(Store(), pointer, "a/"), data)
        with self.assertRaises(ValueError):
            read_png(Store(), dict(pointer, sha256="bad"), "a/")
        data += b"0" * MAX_IMAGE_BYTES
        with self.assertRaises(ValueError):
            read_png(Store(), dict(pointer, sha256=hashlib.sha256(data).hexdigest()), "a/")
