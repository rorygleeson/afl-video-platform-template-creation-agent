"""Dependency-free scenario configuration and immutable run prompt snapshots."""
import hashlib
import json
import re
from pathlib import Path

ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
ATTEMPTS = ("attempt-1", "attempt-2", "attempt-3")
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
