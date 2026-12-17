"""Cloud-only planning and preparation. No model, Gateway or paid image calls."""
import uuid
from tools.scenario_config import (
    load_config_from, storage_id, identifier, digest, MAX_SCENES, configured_manifest, ATTEMPTS, MAX_REVIEW_CALLS,
)
from tools.master_assets import master_keys, pin_png, pin_json

CONFIG_PREFIX = "scenarios/_config/input/"


def prepare(s3, store, bucket, payload, persist):
    sport = identifier(payload.get("sport"))
    name = identifier(payload.get("scenario"))
    team = identifier(payload.get("team_id"))
    scenario = storage_id(sport, name)
    config_versions = {}
    def read(path):
        value, pointer = pin_json(s3, bucket, CONFIG_PREFIX + path)
        config_versions[path] = pointer
        return value

    config = load_config_from(read, sport, name)
    scenes = payload.get("scenes")
    if scenes is None:
        scenes = list(config)
    if (not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES
            or any(not isinstance(scene, str) for scene in scenes)
            or len(set(scenes)) != len(scenes) or not set(scenes) <= set(config)):
        raise ValueError(f"Select 1 to {MAX_SCENES} distinct configured scenes")
    kit_key, original_keys = master_keys(sport, scenario, team, config, scenes)
    kit = pin_png(s3, bucket, kit_key)
    originals = {s: pin_png(s3, bucket, key) for s, key in original_keys.items()}
    run = uuid.uuid4().hex
    items = {s: {"original": originals[s], "references": [kit], "allowed_attempts": list(ATTEMPTS),
                 "filename": config[s]["filename"], "prompt_layers": config[s]["prompt_layers"],
                 "prompt_sha256": digest(config[s]["prompt_layers"])} for s in scenes}
    manifest = {"schema_version": 2, "scenario_id": scenario, "scenario_name": name,
                "sport": sport, "run_id": run, "scene_order": scenes, "items": {team: items},
                "config_versions": config_versions, "prepared_by": "agentcore-runtime"}
    configured_manifest(manifest, scenario, run, team)
    if persist:
        store.create_json(f"scenarios/{scenario}/runs/{run}/manifest.json", manifest)
    return {"status": "READY" if persist else "CHECKED", "run_id": run if persist else None,
            "sport": sport, "scenario_id": scenario, "scenario_name": name, "team_id": team,
            "scenes": [{"id": s, "filename": items[s]["filename"],
                        "prompt_sha256": items[s]["prompt_sha256"]} for s in scenes],
            "initial_edits": len(scenes), "max_paid_edits": len(scenes)*len(ATTEMPTS), "max_paid_reviews": len(scenes)*len(ATTEMPTS)*MAX_REVIEW_CALLS, "master_assets": [kit, *originals.values()],
            "config_versions": config_versions}
