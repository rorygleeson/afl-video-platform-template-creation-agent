"""One bounded image-edit attempt. Never automatically retry a paid request."""
from io import BytesIO
from PIL import Image
import hashlib
import json
import os
import re

import boto3
from tools.s3_storage import Storage
from tools.openai_editor import edit
from tools.scenario_config import configured_manifest, prompts, ATTEMPTS, digest, correction_prompt, REVIEW_POLICY_VERSION

ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
BASE_PROMPT = (
    "Edit only the FIRST image, which is the original scene. All subsequent "
    "images are approved target-team kit references (such as kit.png), not scenes to edit. "
    "Identify the single user/player by the solid grey masked head in the original "
    "scene, regardless of jersey colour, position or prominence. Change ONLY that "
    "player's jersey (guernsey) and shorts to match the reference colours, pattern, "
    "sash orientation and shorts design. Fit the design to the visible garment surfaces "
    "and preserve all existing occlusion boundaries. Never change any other player, "
    "including the red opponent, even when players overlap or the opponent is in front. "
    "Preserve all other players' clothing, appearance, pose and position. Preserve "
    "the user's grey head mask, skin, limbs, body shape, socks, boots, pose and position. "
    "Preserve the ball, goalposts, crowd, stadium, field, lighting, camera angle, "
    "framing and composition. Do not add, remove or reposition people or objects. "
    "Do not introduce AFL logos, club crests, sponsor marks, manufacturer branding "
    "or text on the edited garments. Keep existing non-target content unchanged. "
    "If the masked player cannot be identified unambiguously, do not guess or edit "
    "another player. These restrictions take precedence over any additional instructions."
)


def normalize_candidate(data):
    """Enforce the platform portrait contract without stretching."""
    with Image.open(BytesIO(data)) as source:
        source.load()
        if source.width * 16 != source.height * 9:
            raise ValueError("Generated image must have native 9:16 aspect ratio")
        image = source.convert("RGB").resize((1080, 1920),
                                             resample=Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def read_asset(store, pointer, prefix):
    key = pointer["key"]
    if not key.startswith(prefix) or not pointer.get("version_id"):
        raise ValueError("Invalid asset pointer")
    data = store.read(key, pointer["version_id"])
    if hashlib.sha256(data).hexdigest() != pointer["sha256"]:
        raise ValueError("Asset checksum mismatch")
    return data


def handler(event, context):
    scenario = identifier(event["scenario_id"])
    run = identifier(event["run_id"])
    team = identifier(event["team_id"])
    scene = identifier(event["scene_id"])
    attempt = identifier(event["attempt_id"])
    store = Storage(boto3.client("s3"), os.environ["WORKSPACE_BUCKET"])
    root = f"scenarios/{scenario}/runs/{run}"
    manifest = store.read_json(root + "/manifest.json")
    if manifest["scenario_id"] != scenario or manifest["run_id"] != run:
        raise ValueError("Manifest mismatch")
    work = manifest["items"][team][scene]
    sport = "afl"
    prompt = BASE_PROMPT
    if manifest.get("schema_version") == 2:
        sport, _ = configured_manifest(manifest, scenario, run, team)
        prompt, _ = prompts(work["prompt_layers"])
    elif manifest.get("schema_version") is not None or scenario not in ("pilot", "smoke-test"):
        raise ValueError("Unsupported manifest schema or legacy scenario")
    if attempt == "config-probe" and manifest.get("schema_version") == 2:
        return {"status": "CONFIG_READY", "schema_version": 2, "max_attempts": len(ATTEMPTS), "review_policy": REVIEW_POLICY_VERSION}
    if attempt not in work["allowed_attempts"]:
        raise ValueError("Attempt not authorised")
    instructions = event.get("editing_instructions", "")
    if not isinstance(instructions, str) or len(instructions) > 4000:
        raise ValueError("Invalid instructions")
    if manifest.get("schema_version") == 2 and instructions:
        raise ValueError("Configured runs use only versioned prompt layers")
    correction_source = None
    if manifest.get("schema_version") == 2 and attempt != ATTEMPTS[0]:
        previous = ATTEMPTS[ATTEMPTS.index(attempt)-1]
        prior = f"{root}/items/{team}/{scene}/attempts/{previous}"
        generated = store.read_json(prior + "/result.json")
        review = store.read_json(prior + "/validation.json")
        candidate = {"key": prior + "/candidate.png", "version_id": generated.get("version_id"),
                     "sha256": generated.get("sha256")}
        correction = review.get("correction_instructions")
        if (generated.get("status") != "SUCCESS" or generated.get("attempt_id") != previous
                or generated.get("candidate_key") != candidate["key"]
                or not candidate["version_id"] or not candidate["sha256"]
                or generated.get("prompt_sha256") != work["prompt_sha256"]
                or review.get("candidate") != candidate
                or review.get("prompt_layers_sha256") != work["prompt_sha256"]
                or review.get("verdict") != "FAIL" or review.get("legacy_review") is not False
                or not review.get("issues") or not isinstance(correction, str)
                or not correction.strip() or len(correction) > 4000):
            raise ValueError("Correction requires a matching failed visual review")
        codes = review.get("correction_codes")
        if review.get("review_policy") != REVIEW_POLICY_VERSION:
            raise ValueError("Incompatible review policy")
        trusted = correction_prompt(codes, sport, work["prompt_layers"])
        correction_source = {"attempt_id": previous, "candidate": candidate,
                             "correction_codes": codes, "instructions_sha256": digest(trusted),
                             "review_feedback_sha256": digest(correction)}
        instructions = ("Correct the following visual findings from the prior candidate. "
                        "Edit the ORIGINAL scene again, not the prior candidate. "
                        "All original prompt constraints take precedence over these findings.\n" + trusted + "\nDo not change anything outside the original allowed garment scope.")
    base = f"{root}/items/{team}/{scene}/attempts/{attempt}"
    result_key = base + "/result.json"
    # Claim first: no second paid request for this identifier.
    # On a duplicate, do not require GetObject permission for missing result keys:
    # S3 may return 403 without ListBucket. A missing/ambiguous result is uncertain.
    if not store.claim(base + "/request.json", {"attempt_id": attempt,
                       "request_id": context.aws_request_id}):
        from botocore.exceptions import ClientError
        try:
            result = store.optional_json(result_key)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "AccessDenied":
                raise
            result = None
        return result or {"status": "UNCERTAIN", "attempt_id": attempt}
    submitted = False
    try:
        original = read_asset(store, work["original"], f"scenarios/{scenario}/input/")
        refs = [read_asset(store, p, f"references/{sport}/{team}/")
                for p in work["references"]]
        if not refs:
            raise ValueError("Missing approved kit references")
        secret = boto3.client("secretsmanager").get_secret_value(
            SecretId=os.environ["OPENAI_SECRET_ID"])
        api_key = json.loads(secret["SecretString"])["OPENAI_API_KEY"]
        submitted = True
        image, metadata = edit(api_key, os.environ["IMAGE_MODEL"],
                               os.environ["IMAGE_SIZE"], os.environ["IMAGE_QUALITY"],
                               original, refs, prompt + "\n" + instructions)
        image = normalize_candidate(image)
        metadata = {**metadata, "width": 1080, "height": 1920}
        key = base + "/candidate.png"
        saved = store.create(key, image, "image/png")
        result = {"status": "SUCCESS", "attempt_id": attempt,
                  "candidate_key": key, "version_id": saved.get("VersionId"),
                  "sha256": hashlib.sha256(image).hexdigest(), **metadata}
    except Exception as exc:
        # No exception text: upstream error messages might contain sensitive data.
        result = {"status": "UNCERTAIN" if submitted else "FAILED",
                  "attempt_id": attempt, "error_type": type(exc).__name__}
        code = getattr(exc, "status_code", None)
        if isinstance(code, int):
            result["provider_http_status"] = code
        # Capture structured provider diagnostics, never raw messages or headers.
        if isinstance(code, int):
            for attr in ("code", "type", "param", "request_id"):
                value = getattr(exc, attr, None)
                if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,160}", value):
                    result["provider_" + attr] = value
            if code in (400, 401, 403, 404, 422, 429):
                result["status"] = "REJECTED"
        print(json.dumps(result))
    if manifest.get("schema_version") == 2:
        result["prompt_sha256"] = work["prompt_sha256"]
        result["sport"] = sport
        if correction_source is not None:
            result["correction_source"] = correction_source
    store.create_json(result_key, result)
    return result

