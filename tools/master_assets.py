"""Read-only inventory of versioned S3 master assets, used by Runtime."""
import hashlib
import json

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def master_keys(sport, scenario, team, config, scenes):
    return (
        f"references/{sport}/{team}/kit.png",
        {scene: f"scenarios/{scenario}/input/master/{config[scene]['filename']}"
         for scene in scenes},
    )


def read_versioned(s3, bucket, key):
    """Read bytes and version from a single GET; never mutate a master."""
    response = s3.get_object(Bucket=bucket, Key=key)
    with response["Body"] as body:
        version = response.get("VersionId")
        if not isinstance(version, str) or not version or version == "null":
            raise ValueError(f"Master asset is not versioned: {key}")
        # Hash exactly the object version returned. Do not use ETag as a SHA-256.
        data = body.read()
    return data, {"key": key, "version_id": version, "sha256": hashlib.sha256(data).hexdigest()}


def pin_png(s3, bucket, key):
    data, pointer = read_versioned(s3, bucket, key)
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError(f"Master asset is not a PNG: {key}")
    return pointer


def pin_json(s3, bucket, key):
    data, pointer = read_versioned(s3, bucket, key)
    if len(data) > 512_000:
        raise ValueError(f"Configuration is too large: {key}")
    return json.loads(data), pointer
