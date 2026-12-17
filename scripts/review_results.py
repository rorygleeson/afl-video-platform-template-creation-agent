"""Read saved validation alongside a generation result; fail closed."""
import json


def attach_review(s3, bucket, base, result, expected_prompt):
    try:
        with s3.get_object(Bucket=bucket, Key=base + "/validation.json")["Body"] as body:
            review = json.load(body)
        expected = {"key": result["candidate_key"], "version_id": result["version_id"],
                    "sha256": result["sha256"]}
        if (review.get("candidate") != expected
                or review.get("prompt_layers_sha256") != expected_prompt
                or review.get("verdict") not in ("PASS", "FAIL", "NEEDS_REVIEW")):
            raise ValueError("Validation metadata mismatch")
        result["validation"] = review
    except Exception as exc:
        result["validation"] = {"verdict": "NEEDS_REVIEW", "issues": [type(exc).__name__]}
