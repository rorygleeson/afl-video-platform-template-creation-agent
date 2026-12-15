"""Small S3 adapter shared by the Lambda and future Runtime."""
import json
from botocore.exceptions import ClientError


class Storage:
    def __init__(self, client, bucket):
        self.client, self.bucket = client, bucket

    def read(self, key, version=None):
        args = {"Bucket": self.bucket, "Key": key}
        if version:
            args["VersionId"] = version
        response = self.client.get_object(**args)
        with response["Body"] as body:
            return body.read()

    def read_json(self, key):
        return json.loads(self.read(key))

    def optional_json(self, key):
        try:
            return self.read_json(key)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404", "NotFound"):
                return None
            raise

    def create(self, key, data, content_type):
        return self.client.put_object(Bucket=self.bucket, Key=key,
                                      Body=data, ContentType=content_type,
                                      IfNoneMatch="*")

    def create_json(self, key, value):
        return self.create(key, json.dumps(value).encode(), "application/json")

    def claim(self, key, value):
        try:
            self.create_json(key, value)
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("PreconditionFailed", "412", "ConditionalRequestConflict", "409"):
                return False
            raise
