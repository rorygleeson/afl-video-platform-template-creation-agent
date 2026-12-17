import json
import unittest
from agent.validator import parse_verdict, read_png, MAX_IMAGE_BYTES, PNG_SIGNATURE, output_config, ReviewResponseError
import hashlib


def response(value, stop="end_turn"):
    return {"stopReason": stop, "output": {"message": {"content": [{"text": json.dumps({"review": value})}]}}}


class ValidationTests(unittest.TestCase):
    def test_parse_pass_and_fail(self):
        good = {"verdict": "PASS", "issues": [], "correction_instructions": "", "correction_codes": []}
        bad = {"verdict": "FAIL", "issues": ["Opponent changed"], "correction_instructions": "Preserve opponent", "correction_codes": ["OTHER_PLAYER_PRESERVATION"]}
        self.assertEqual(parse_verdict(response({"verdict": "PASS"})), good)
        self.assertEqual(parse_verdict(response(bad)), bad)

    def test_schema_rejects_contradictory_and_truncated_output(self):
        for val in [
            {"verdict": "PASS", "issues": ["Wrong jersey"], "correction_instructions": "", "correction_codes": []},
            {"verdict": "FAIL", "issues": [], "correction_instructions": "", "correction_codes": []},
            {"verdict": "NEEDS_REVIEW", "issues": [], "correction_instructions": "", "correction_codes": []},
            {"verdict": "YES", "issues": [], "correction_instructions": "", "correction_codes": []},
        ]:
            with self.assertRaises(ValueError):
                parse_verdict(response(val))
        with self.assertRaises(ValueError):
            parse_verdict(response({"verdict": "PASS", "issues": [], "correction_instructions": "", "correction_codes": []}, "max_tokens"))

    def test_distinct_wire_schema_and_exact_regression(self):
        schema = json.loads(output_config(["TOP_DESIGN", "SOCK_DESIGN"])["textFormat"]["structure"]["jsonSchema"]["schema"])
        variants = {v["properties"]["verdict"]["const"]: v
                    for v in schema["properties"]["review"]["anyOf"]}
        self.assertEqual(variants["PASS"]["required"], ["verdict"])
        self.assertFalse(variants["PASS"]["additionalProperties"])
        self.assertEqual(set(variants["NEEDS_REVIEW"]["required"]), {"verdict", "issues"})
        self.assertEqual(set(variants["FAIL"]["required"]), {"verdict", "issues", "correction_instructions", "correction_codes"})
        self.assertEqual(variants["FAIL"]["properties"]["correction_codes"]["minItems"], 1)
        bad = {"verdict": "PASS", "issues": [], "correction_codes": ["TOP_DESIGN", "SOCK_DESIGN"],
               "correction_instructions": "No material defects found."}
        with self.assertRaisesRegex(ReviewResponseError, "CONTRADICTORY_PASS"):
            parse_verdict(response(bad))
        uncertain = {"verdict": "NEEDS_REVIEW", "issues": ["Target materially ambiguous"]}
        self.assertEqual(parse_verdict(response(uncertain)),
                         {**uncertain, "correction_codes": [], "correction_instructions": ""})

    def test_invalid_correction_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_verdict(response({"verdict": "FAIL", "issues": ["Wrong socks"],
                "correction_instructions": "Change socks", "correction_codes": ["SOCK_DESIGN"]}),
                allowed_codes=["TOP_DESIGN"])
        with self.assertRaises(ValueError):
            parse_verdict(response({"verdict": "NEEDS_REVIEW", "issues": ["Hidden stripe"],
                "correction_instructions": "Try changing shorts", "correction_codes": ["BOTTOM_DESIGN"]}))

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
