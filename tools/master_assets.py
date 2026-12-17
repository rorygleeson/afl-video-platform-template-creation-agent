"""Local read-only inventory of versioned S3 master PNGs."""
import hashlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def master_keys(sport, scenario, team, config, scenes):
    return (
        f"references/{sport}/{team}/kit.png",
        {scene: f"scenarios/{scenario}/input/master/{config[scene]['filename']}"
         for scene in scenes},
    )


def pin_png(s3, bucket, key):
    """Read the bytes and version from the same GET; never upload or mutate a master."""
    response = s3.get_object(Bucket=bucket, Key=key)
    with response["Body"] as body:
        version = response.get("VersionId")
        if not isinstance(version, str) or not version or version == "null":
            raise ValueError(f"Master asset is not versioned: {key}")
        # Hash exactly the object version returned. Do not use ETag as a SHA-256.
        data = body.read()
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError(f"Master asset is not a PNG: {key}")
    return {"key": key, "version_id": version, "sha256": hashlib.sha256(data).hexdigest()}
