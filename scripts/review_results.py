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


def scene_status(s3, bucket, base, keys):
    """Read durable S3 evidence only; never invoke or retry generation."""
    def read(name):
        with s3.get_object(Bucket=bucket, Key=base + name)["Body"] as body:
            return json.load(body)
    if base + "validation.json" in keys:
        return "CLAUDE " + read("validation.json").get("verdict", "UNKNOWN")
    if base + "validation-request.json" in keys:
        return "CLAUDE REVIEWING"
    if base + "result.json" in keys:
        state = read("result.json").get("status", "UNKNOWN")
        return "GENERATED; awaiting team review" if state == "SUCCESS" else state
    if base + "candidate.png" in keys:
        return "SAVED; awaiting result"
    if base + "request.json" in keys:
        return "OPENAI GENERATING"
    return "NOT STARTED"


def usage_summary(results, fields=("input_tokens", "output_tokens", "total_tokens")):
    generation = dict.fromkeys(fields, 0)
    review = dict.fromkeys(("inputTokens", "outputTokens", "totalTokens"), 0)
    known_generation = known_review = 0
    for result in results:
        usage = result.get("usage") or {}
        if all(type(usage.get(k)) is int for k in generation):
            known_generation += 1
            for k in generation:
                generation[k] += usage[k]
        usage = result.get("validation", {}).get("usage") or {}
        if all(type(usage.get(k)) is int for k in review):
            known_review += 1
            for k in review:
                review[k] += usage[k]
    return {"openai_known_usage": generation, "openai_scenes_with_known_usage": known_generation,
            "bedrock_known_usage": review, "bedrock_scenes_with_known_usage": known_review}
