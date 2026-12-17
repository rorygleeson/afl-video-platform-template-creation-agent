"""Runtime-owned single/all-team planning and asynchronous, checkpointed generation."""
import uuid
import time
from agent.events import event
from tools.scenario_config import (
    load_config_from, storage_id, identifier, digest, MAX_SCENES, configured_manifest, ATTEMPTS, MAX_REVIEW_CALLS,
)
from tools.master_assets import pin_png, pin_json
from agent.preparation import CONFIG_PREFIX

MAX_BATCH_EDITS = 60
# Leave 15 minutes for in-flight work/checkpoints before the microVM 8-hour limit.
MAX_BATCH_WORK_SECONDS = 7 * 3600 + 45 * 60


def discover_teams(s3, bucket, sport):
    prefix = f"references/{sport}/"
    teams = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            rest = obj["Key"][len(prefix):].split("/")
            if len(rest) == 2 and rest[1] == "kit.png":
                teams.add(identifier(rest[0]))
    return sorted(teams)


def prepare_batch(s3, store, bucket, payload, persist):
    sport = identifier(payload.get("sport"))
    name = identifier(payload.get("scenario"))
    scenario = storage_id(sport, name)
    all_teams, selected = payload.get("all_teams"), payload.get("team_id")
    expected = payload.get("expected_teams")
    if all_teams is True and selected is None:
        teams = discover_teams(s3, bucket, sport)
        if expected is not None and (type(expected) is not int or expected != len(teams)):
            raise ValueError(f"Expected {expected} master teams; discovered {len(teams)}")
    elif all_teams in (None, False) and selected is not None and expected is None:
        teams = [identifier(selected)]
    else:
        raise ValueError("Select exactly one team_id or all_teams=true")
    if not teams:
        raise ValueError("No master team kits")
    versions = {}
    def read(path):
        value, pointer = pin_json(s3, bucket, CONFIG_PREFIX + path)
        versions[path] = pointer
        return value
    config = load_config_from(read, sport, name)
    scenes = payload.get("scenes")
    if scenes is None:
        scenes = list(config)
    if (not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES
            or any(not isinstance(scene, str) for scene in scenes)
            or len(set(scenes)) != len(scenes) or not set(scenes) <= set(config)):
        raise ValueError(f"Select 1 to {MAX_SCENES} distinct configured scenes")
    if len(teams) * len(scenes) > MAX_BATCH_EDITS:
        raise ValueError(f"Batch exceeds {MAX_BATCH_EDITS} edits; select fewer scenes")
    # Read shared assets exactly once, so all child manifests have identical versions.
    originals = {scene: pin_png(s3, bucket,
                    f"scenarios/{scenario}/input/master/{config[scene]['filename']}") for scene in scenes}
    kits = {team: pin_png(s3, bucket, f"references/{sport}/{team}/kit.png") for team in teams}
    batch_id = uuid.uuid4().hex
    runs = {}
    manifests = {}
    scene_meta = [{"id": s, "filename": config[s]["filename"],
                   "prompt_sha256": digest(config[s]["prompt_layers"])} for s in scenes]
    for team in teams:
        run = uuid.uuid4().hex
        runs[team] = run
        items = {s: {"original": originals[s], "references": [kits[team]],
                     "allowed_attempts": list(ATTEMPTS), "filename": config[s]["filename"],
                     "prompt_layers": config[s]["prompt_layers"],
                     "prompt_sha256": digest(config[s]["prompt_layers"])} for s in scenes}
        manifest = {"schema_version": 2, "scenario_id": scenario, "scenario_name": name,
                    "sport": sport, "run_id": run, "scene_order": scenes,
                    "items": {team: items}, "config_versions": versions,
                    "prepared_by": "agentcore-runtime", "batch_id": batch_id}
        configured_manifest(manifest, scenario, run, team)
        manifests[team] = manifest
    batch = {"schema_version": 1, "batch_id": batch_id, "sport": sport,
             "scenario_id": scenario, "scenario_name": name, "teams": teams,
             "runs": runs, "scenes": scene_meta, "initial_edits": len(teams)*len(scenes),
             "max_paid_edits": len(teams)*len(scenes)*len(ATTEMPTS),
             "max_paid_reviews": len(teams)*len(scenes)*len(ATTEMPTS)*MAX_REVIEW_CALLS,
             "config_versions": versions, "master_assets": [*originals.values(), *kits.values()]}
    if persist:
        for team in teams:
            store.create_json(f"scenarios/{scenario}/runs/{runs[team]}/manifest.json", manifests[team])
        store.create_json(f"scenarios/{scenario}/runs/{batch_id}/batch.json", batch)
    return {**batch, "status": "READY" if persist else "CHECKED",
            "batch_id": batch_id if persist else None, "runs": runs if persist else {}}


def validate_batch(store, scenario, batch_id):
    import re
    if not isinstance(batch_id, str) or not re.fullmatch("[0-9a-f]{32}", batch_id):
        raise ValueError("Invalid batch ID")
    if not isinstance(scenario, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,79}", scenario):
        raise ValueError("Invalid scenario ID")
    root = f"scenarios/{scenario}/runs/{batch_id}"
    batch = store.read_json(root + "/batch.json")
    teams, runs = batch["teams"], batch["runs"]
    scene_ids = [s["id"] for s in batch["scenes"]]
    if (batch.get("schema_version") != 1 or batch["batch_id"] != batch_id
            or batch["scenario_id"] != scenario or storage_id(batch["sport"], batch["scenario_name"]) != scenario
            or not teams or len(set(teams)) != len(teams) or set(teams) != set(runs)
            or len(set(runs.values())) != len(teams)
            or not 1 <= len(scene_ids) <= MAX_SCENES
            or len(teams) * len(scene_ids) != batch["initial_edits"]
            or batch["max_paid_edits"] != batch["initial_edits"] * len(ATTEMPTS)
            or batch["max_paid_reviews"] != batch["max_paid_edits"] * MAX_REVIEW_CALLS
            or batch["initial_edits"] > MAX_BATCH_EDITS):
        raise ValueError("Invalid batch scope")
    for team in teams:
        identifier(team)
        run = runs[team]
        if not isinstance(run, str) or not re.fullmatch("[0-9a-f]{32}", run):
            raise ValueError("Invalid child run ID")
        manifest = store.read_json(f"scenarios/{scenario}/runs/{run}/manifest.json")
        _, order = configured_manifest(manifest, scenario, run, team)
        if manifest.get("batch_id") != batch_id or order != scene_ids:
            raise ValueError("Child manifest scope mismatch")
        for scene in batch["scenes"]:
            item = manifest["items"][team][scene["id"]]
            if (item["prompt_sha256"] != scene["prompt_sha256"]
                    or item["allowed_attempts"] != list(ATTEMPTS)
                    or item["filename"] != scene["filename"]):
                raise ValueError("Child manifest metadata mismatch")
    return root, batch


def execute_batch(store, root, batch, generate, *, work_seconds=MAX_BATCH_WORK_SECONDS):
    """Called once by the tracked background task; stop on first failed/uncertain child."""
    outcomes = {}
    status = "SUCCESS"
    started = time.monotonic()
    deadline = started + min(work_seconds, MAX_BATCH_WORK_SECONDS)
    stop_reason = None
    scope = {"batch_id": batch["batch_id"], "scenario_id": batch["scenario_id"]}
    event("batch_started", **scope, team_count=len(batch["teams"]), max_paid_edits=batch["max_paid_edits"])
    try:
        for team in batch["teams"]:
            if time.monotonic() >= deadline:
                status, stop_reason = "INCOMPLETE", "BATCH_TIME_LIMIT"
                event("batch_time_limit", **scope, team_id=team)
                break
            store.create_json(f"{root}/progress/{team}-started.json", {"team_id": team})
            event("batch_team_started", **scope, team_id=team, run_id=batch["runs"][team])
            outcome = generate({"operation": "generate_configured_set",
                                "scenario_id": batch["scenario_id"],
                                "run_id": batch["runs"][team], "team_id": team}, deadline=deadline)
            outcomes[team] = outcome
            store.create_json(f"{root}/progress/{team}-result.json", outcome)
            event("batch_team_finished", **scope, team_id=team, run_id=batch["runs"][team], status=outcome.get("status"))
            if outcome.get("status") != "SUCCESS":
                status = "INCOMPLETE"
                stop_reason = outcome.get("reason")
                break
    except Exception as exc:
        status = "UNCERTAIN"
        outcomes["batch_error"] = {"error_type": type(exc).__name__}
    result = {"batch_id": batch["batch_id"], "status": status, "results": outcomes,
              "production_approved": False}
    if stop_reason:
        result["reason"] = stop_reason
    store.create_json(root + "/batch-result.json", result)
    event("batch_finished", **scope, status=status, teams_processed=len(outcomes), started=started)
    return result
