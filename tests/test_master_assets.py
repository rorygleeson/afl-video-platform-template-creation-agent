import hashlib
import io
import unittest
from tools.master_assets import master_keys, pin_png, PNG_SIGNATURE


class FakeS3:
    def __init__(self, version, data):
        self.version = version
        self.data = data
        self.calls = []
    def get_object(self, **kwargs):
        self.calls.append(kwargs)
        return {"VersionId": self.version, "Body": io.BytesIO(self.data)}


class MasterAssetTests(unittest.TestCase):
    def test_master_path_separates_sport_team_and_scenario(self):
        kit, scenes = master_keys("afl", "afl--spectacular-mark", "north-melbourne",
                                  {"scene1": {"filename": "scene1-start-masked.png"}}, ["scene1"])
        self.assertEqual(kit, "references/afl/north-melbourne/kit.png")
        self.assertEqual(scenes["scene1"], "scenarios/afl--spectacular-mark/input/master/scene1-start-masked.png")

    def test_version_and_sha_are_from_same_read(self):
        data = PNG_SIGNATURE + b"fake body"
        s3 = FakeS3("version-1", data)
        pointer = pin_png(s3, "bucket", "references/afl/richmond/kit.png")
        self.assertEqual(pointer["version_id"], "version-1")
        self.assertEqual(pointer["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(len(s3.calls), 1)

    def test_refuse_unversioned_or_non_png_assets(self):
        for version, data in [(None, PNG_SIGNATURE), ("null", PNG_SIGNATURE), ("v1", b"not a PNG")]:
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    pin_png(FakeS3(version, data), "bucket", "key")
