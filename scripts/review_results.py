"""Read saved validation alongside a generation result; fail closed."""
import json
from tools.scenario_config import ATTEMPTS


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


def latest_scene_status(s3, bucket, prefix, keys):
    for attempt in reversed(ATTEMPTS):
        base = prefix + attempt + "/"
        if any(key.startswith(base) for key in keys):
            return attempt + ": " + scene_status(s3, bucket, base, keys)
    return "NOT STARTED"


def collect_scene(s3, bucket, prefix, expected_prompt):
    keys = {obj["Key"] for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix) for obj in page.get("Contents", [])}
    attempts = {}
    for attempt in ATTEMPTS:
        base = prefix + attempt
        if not any(key.startswith(base + "/") for key in keys):
            continue
        try:
            with s3.get_object(Bucket=bucket, Key=base + "/result.json")["Body"] as body:
                result = json.load(body)
            if result.get("attempt_id") != attempt:
                raise ValueError("Attempt mismatch")
            if result.get("status") == "SUCCESS":
                attach_review(s3, bucket, base, result, expected_prompt)
        except Exception as exc:
            result = {"status": "NO_READABLE_RESULT", "error_type": type(exc).__name__, "attempt_id": attempt}
        attempts[attempt] = result
    if not attempts:
        return {"status": "NOT_STARTED", "attempts": {}}, None
    latest = next(reversed(attempts))
    return {**attempts[latest], "attempts": attempts}, prefix + latest


def usage_summary(results, fields=("input_tokens", "output_tokens", "total_tokens")):
    generation = dict.fromkeys(fields, 0)
    review = dict.fromkeys(("inputTokens", "outputTokens", "totalTokens"), 0)
    known_generation = known_review = known_review_calls = 0
    for result in (attempt for scene in results for attempt in (scene["attempts"].values() if "attempts" in scene else [scene])):
        usage = result.get("usage") or {}
        if all(type(usage.get(k)) is int for k in generation):
            known_generation += 1
            for k in generation:
                generation[k] += usage[k]
        validation = result.get("validation", {})
        usage = validation.get("usage") or {}
        calls = validation.get("review_calls")
        if isinstance(calls, list):
            known_review_calls += sum(all(type((call.get("usage") or {}).get(k)) is int for k in review) for call in calls)
        elif all(type(usage.get(k)) is int for k in review):
            known_review_calls += 1
        if all(type(usage.get(k)) is int for k in review):
            known_review += 1
            for k in review:
                review[k] += usage[k]
    return {"openai_known_usage": generation, "openai_attempts_with_known_usage": known_generation,
            "bedrock_known_usage": review, "bedrock_attempts_with_known_usage": known_review,
            "bedrock_calls_with_known_usage": known_review_calls}
