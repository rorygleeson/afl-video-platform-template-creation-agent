"""Dependency-free scenario configuration and immutable run prompt snapshots."""
import hashlib
import json
import re
from pathlib import Path

ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
ATTEMPTS = ("attempt-1", "attempt-2", "attempt-3")
MAX_REVIEW_CALLS = 2
REVIEW_POLICY_VERSION = 2
# Only these trusted instructions reach the editor; model prose is review metadata.
CORRECTION_RECIPES = {
    "TOP_DESIGN": "Match the target player's allowed upper garment colours, pattern and visible design, including sash orientation/width relative to the body where applicable.",
    "BOTTOM_DESIGN": "Match the target player's allowed lower garment colours and visible seam/stripe design without changing pose or inventing hidden details.",
    "SOCK_DESIGN": "Match the AFL grey-masked player's socks to the reference colours and pattern; preserve length, fit, occlusions and boots.",
    "TARGET_PRESERVATION": "Apply the allowed kit edit only to the identified target; preserve the original target mask, skin, body, pose, boots and all non-authorised clothing.",
    "OTHER_PLAYER_PRESERVATION": "Restore and preserve all other people exactly as in the original, including their clothing, pose and occlusions.",
    "SCENE_PRESERVATION": "Preserve original objects, ball, scene, background, camera, lighting, framing and composition.",
    "UNWANTED_MARKS": "Do not introduce logos, crests, sponsor or manufacturer marks, or text on edited garments."
}


def correction_codes_for(sport, snapshot):
    codes = list(CORRECTION_RECIPES)
    # Historical and non-AFL prompt snapshots do not authorise sock changes.
    if sport != "afl" or not snapshot["sport"]["version"].isdigit() or int(snapshot["sport"]["version"]) < 2:
        codes.remove("SOCK_DESIGN")
    return codes


def correction_prompt(codes, sport, snapshot):
    allowed = correction_codes_for(sport, snapshot)
    if (not isinstance(codes, list) or not codes or any(not isinstance(c, str) or c not in allowed for c in codes)
            or len(set(codes)) != len(codes)):
        raise ValueError("Invalid or unauthorised correction codes")
    return "\n".join(CORRECTION_RECIPES[c] for c in codes)


MAX_SCENES = 4  # Bounded synchronous invocation; split larger scenarios into batches.


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value) or "--" in value:
        raise ValueError("Invalid identifier")
    return value


def storage_id(sport, scenario):
    value = f"{identifier(sport)}--{identifier(scenario)}"
    if len(value) > 80:
        raise ValueError("Combined sport/scenario identifier too long")
    return value


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=True).encode()).hexdigest()


def layer(value):
    if not isinstance(value, dict) or not isinstance(value.get("version"), str) or not value["version"]:
        raise ValueError("Prompt layer requires a version")
    for key in ("generation", "validation"):
        if not isinstance(value.get(key), str) or len(value[key]) > 4000:
            raise ValueError(f"Invalid {key} prompt")
    return {key: value[key] for key in ("version", "generation", "validation")}


def load_config(root, sport, scenario):
    root = Path(root)
    return load_config_from(lambda path: json.loads((root / path).read_text(encoding="utf-8")), sport, scenario)


def load_config_from(read, sport, scenario):
    """Load the same prompt hierarchy from local files or an S3-backed reader."""
    identifier(sport)
    identifier(scenario)
    global_prompt = layer(read("prompts/global.json"))
    sport_prompt = layer(read(f"prompts/{sport}.json"))
    config = read(f"scenarios/{sport}/{scenario}.json")
    if config["sport"] != sport or config["scenario_id"] != scenario:
        raise ValueError("Scenario identity mismatch")
    scenario_prompt = layer(config)
    scenes = config["scenes"]
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Scenario needs at least one scene")
    seen = set()
    result = {}
    for scene in scenes:
        scene_id = identifier(scene["id"])
        filename = scene["filename"]
        if (not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.png", filename, re.I)
                or scene_id in seen or filename.casefold() in {x["filename"].casefold() for x in result.values()}):
            raise ValueError("Invalid or duplicate scene ID/filename")
        seen.add(scene_id)
        scene_prompt = layer(scene.get("prompt", {"version": "1", "generation": "", "validation": ""}))
        snapshot = {"global": global_prompt, "sport": sport_prompt,
                    "scenario": scenario_prompt, "scene": scene_prompt}
        prompts(snapshot)
        result[scene_id] = {"filename": filename, "prompt_layers": snapshot}
    return result


def prompts(snapshot):
    layers = [layer(snapshot[key]) for key in ("global", "sport", "scenario", "scene")]
    generation = "\n".join(x["generation"] for x in layers if x["generation"])
    validation = "\n".join(x["validation"] for x in layers if x["validation"])
    if not generation or not validation or len(generation) > 12000 or len(validation) > 12000:
        raise ValueError("Missing or oversized combined prompts")
    return generation, validation


def configured_manifest(manifest, scenario, run, team):
    """Validate new-format run metadata; no arbitrary key or scene selection from caller."""
    if manifest.get("schema_version") != 2 or manifest.get("scenario_id") != scenario or manifest.get("run_id") != run:
        raise ValueError("Manifest identity/schema mismatch")
    sport = identifier(manifest["sport"])
    if storage_id(sport, manifest["scenario_name"]) != scenario:
        raise ValueError("Storage namespace mismatch")
    identifier(team)
    items = manifest["items"]
    if set(items) != {team}:
        raise ValueError("Exactly one team per run")
    order = manifest["scene_order"]
    if not isinstance(order, list) or not 1 <= len(order) <= MAX_SCENES:
        raise ValueError("Invalid batch size")
    if len(set(order)) != len(order) or set(order) != set(items[team]):
        raise ValueError("Scene order mismatch")
    for scene in order:
        identifier(scene)
        item = items[team][scene]
        if item["allowed_attempts"] not in ([ATTEMPTS[0]], list(ATTEMPTS)):
            raise ValueError("Invalid attempt allowance")
        prompts(item["prompt_layers"])
        if digest(item["prompt_layers"]) != item["prompt_sha256"]:
            raise ValueError("Prompt snapshot checksum mismatch")
    return sport, order
