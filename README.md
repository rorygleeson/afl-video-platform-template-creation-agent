# AFL Video Platform — Template Creation Agent

An AI agent designed to automate the creation of team-specific reference image templates for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform).

## IAM roles and permissions — deployed AWS configuration

The three execution roles below were checked against the actual AWS CLI output on
**17 December 2026** (account `134387458447`, region `us-east-1`). Each service uses
its own role; the laptop never passes its AWS access keys or OpenAI API key to the
agent. A **trust policy** controls who can assume a role. A **permissions policy**
controls what the assumed role can do.

```text
Laptop (IAM user NewLaptop; signs AWS API request)
    |
    v
AgentCore Runtime  [AFLTemplateAgentRuntimeRole]
    |-- Bedrock / Claude: visual review and correction findings
    |-- S3: read masters/config; write run/validation state
    |-- CloudWatch / X-Ray: telemetry
    |
    v  Gateway MCP request (SigV4)
AgentCore Gateway  [AFLTemplateAgentGatewayRole]
    |
    v  lambda:InvokeFunction
Image editor Lambda  [AFLTemplateImageToolRole]
    |-- S3: read pinned originals/kits and previous review; save candidates
    |-- Secrets Manager: retrieve the OpenAI key
    |-- OpenAI API: edit image
    |-- CloudWatch Logs: execution logs
```

| Role | Trusted principal | Permissions and responsibility | Full policy |
|---|---|---|---|
| `AFLTemplateAgentRuntimeRole` | `bedrock-agentcore.amazonaws.com`, restricted to this account, region and Runtime name prefix | Claude inference, specific Gateway invocation, workspace listing/reads, run-state writes, explicit approved-asset write denial and telemetry | [Runtime role](#runtime-role-policy-and-trust) |
| `AFLTemplateAgentGatewayRole` | `bedrock-agentcore.amazonaws.com`, restricted to this account, region and Gateway name prefix | Invoke only `afl-template-image-editor`; no direct S3, model or secret permissions | [Gateway role](#gateway-role-policy-and-trust) |
| `AFLTemplateImageToolRole` | `lambda.amazonaws.com` | Read versioned originals/kits, read run records (including Claude FAIL findings), write attempt objects, retrieve one OpenAI secret, log execution | [Lambda role](#lambda-role-policy-and-trust) |

The laptop initially uses the existing IAM user `NewLaptop` and its AWS CLI
profile to deploy, upload inputs, invoke Runtime and download results. Its identity
policy is not included in this service-role snapshot because it has not been
retrieved/reviewed. It is separate from the three execution roles. The Runtime
calls Claude and Gateway; Gateway calls Lambda; Lambda calls OpenAI. Runtime does
not need Lambda invocation or Secrets Manager permissions; Gateway does not need
access to the image assets. No IAM changes were required for the initial
correction-workflow test. Live testing after redeployment is still required.

**Security follow-up:** the current Lambda attempt-write resource wildcard also
matches validation records, and Runtime's run-write permission also matches candidate
records. Application code separates these responsibilities and uses conditional
writes, but the IAM policies do not enforce that separation. Before production,
narrow each role's write scope to its owned record types; review all attached
policies, boundaries, SCPs and resource policies as appropriate. These are a snapshot,
not a new provisioning script or a complete effective-access audit.

[Full deployed IAM policy and trust JSON (appendix)](#appendix--deployed-iam-policies-and-trust-relationships).

## Multi-sport configuration — next deployment (17 December 2026)

The original Richmond pilot was for Spectacular Mark. Its three original PNGs now
live under scenarios/afl/spectacular-mark/input on the laptop; historical candidates
remain in S3. The developer completed manual inspection and removed legacy local
pilot and smoke-test folders. Do not recreate those paths for routine generation. The following
configuration-driven implementation supersedes the hardcoded pilot for new scenarios;
older milestone instructions below are retained for the verified legacy smoke tests.

### Where to put files

```text
config/
  prompts/global.json
  prompts/afl.json
  prompts/cricket.json
  scenarios/afl/spectacular-mark.json
  scenarios/cricket/ashes-winning-six.json
references/afl/<team>/kit.png
references/cricket/<team>/kit.png
scenarios/afl/spectacular-mark/input/scene1-start-masked.png
scenarios/afl/spectacular-mark/input/scene2-start-masked.png
scenarios/afl/spectacular-mark/input/scene3-start-masked.png
scenarios/cricket/ashes-winning-six/input/scene1.png
```

The cricket configuration is an **untested example**, not a deployed cricket scenario.
Keep each team's kit in its own folder. Use the exact production team IDs for AFL
export compatibility; underscores and hyphens are accepted. Local references and
scenario image folders remain Git-ignored. Configuration JSON is tracked separately
under config/ so it can be versioned without committing image assets.

### Adding a team, scenario or sport

There is **no central list** of sports, scenarios or teams to maintain. Runtime
loads configuration from S3 by sport and scenario ID and selects the kit by team ID.

| What is new? | What do I add or change? |
|---|---|
| Another team in an existing sport | Add and upload references/<sport>/<team>/kit.png; no prompt JSON change |
| Another scenario in an existing sport | One new config/scenarios/<sport>/<scenario>.json plus that scenario's input PNGs |
| Another sport | One new config/prompts/<sport>.json, its team kits, at least one scenario JSON and corresponding input PNGs; verify IAM reference read access |
| Another scene within a scenario | Add its id and filename to that scenario's scenes array and add the PNG; optional scene prompt |
| Change the instructions | Edit only the relevant layer and increment its version; existing runs retain their snapshots |

For a second AFL scenario, create
`config/scenarios/afl/training-mark.json` (do not change the existing
spectacular-mark.json):

```json
{
  "sport": "afl",
  "scenario_id": "training-mark",
  "version": "1",
  "generation": "Preserve the marking action and every other player.",
  "validation": "Check the marking action and all opposition players.",
  "scenes": [
    {"id": "scene1", "filename": "scene1-start-masked.png"},
    {"id": "scene2", "filename": "scene2-start-masked.png", "prompt": {
      "version": "1",
      "generation": "Preserve the player's raised arms and football.",
      "validation": "Check raised arms and ball position."
    }}
  ]
}
```

The sport and scenario IDs must match their folder/file names; use lower-case
letters, numbers, hyphens or underscores. The image filenames must match the
actual PNGs (in this example, two images under
`scenarios/afl/training-mark/input/`). The scene prompt is optional. Reuse
existing AFL team kit references and the global and AFL prompt JSON unchanged.
For a brand-new sport, copy an existing sport prompt as a starting point and
replace its generation and validation garment/equipment rules.

After uploading the config and scene images, ask the deployed Runtime for a read-only plan (no paid model calls):

```cmd
python -m scripts.generate_scenario --sport afl --scenario training-mark --team richmond --runtime-arn YOUR_RUNTIME_ARN --plan
```

Only the selected configuration and inputs are loaded. Author JSON in Git, then
sync config/prompts and config/scenarios to S3 after changes (commands below). Runtime
reads and snapshots the exact config versions itself. No rebuild for routine config
edits once the updated Runtime is deployed. Root-level scenario and reference images
remain Git-ignored.

Twenty-eight offline unit tests include two sports through mocked Runtime/Lambda calls,
cross-sport reference rejection, adding new scenarios/sports without changing code,
and prompt checksum verification. Real AWS permissions, MCP calls and image quality
for this version still need live verification.

### Prompt hierarchy

Every layer contains version, generation and validation strings: global preservation
rules, sport-specific garment rules, scenario instructions, and an optional per-scene
prompt object. A scenario defines ordered scene IDs and PNG filenames. Edit/add config
files to add sports, scenes or prompts; no code rebuild is needed for those changes
after the new Lambda and Runtime have been deployed. Do not override global
preservation rules. Validation instructions drive Claude visual assessment inside Runtime.
The validator and bounded targeted correction are implemented in source; live cloud verification is pending.

Runtime reads the selected S3 config and masters, validates them and snapshots all
prompt layers with SHA-256 per scene into an S3 run manifest. The laptop sends the
selection and receives the scope and run ID. After explicit confirmation, it invokes
Runtime again; Runtime reads the manifest and calls Gateway MCP sequentially. Lambda constructs the editing
prompt from the verified snapshot; it rejects arbitrary additional editing instructions
for configured runs. A no-image compatibility probe prevents the new Runtime from
submitting a paid request to the old Lambda. Existing pilot/smoke operations still
use their legacy AFL prompt. Results record the prompt checksum and sport.

The S3 namespace is intentionally flat at the scenario level to retain the existing
MCP schema and minimise IAM changes:

```text
references/<sport>/<team>/kit.png
scenarios/_config/input/prompts/<sport>.json
scenarios/_config/input/prompts/global.json
scenarios/_config/input/scenarios/<sport>/<scenario>.json
scenarios/<sport>--<scenario>/input/master/<scene-filename>.png
scenarios/<sport>--<scenario>/runs/<run-id>/manifest.json
scenarios/<sport>--<scenario>/runs/<run-id>/items/<team>/<scene>/attempts/attempt-1/
```

No new S3 bucket, Gateway, target schema or role is required. Check the existing
Runtime role can read configurations at scenarios/_config/input/*, master references
and scenario inputs and can create manifests under scenarios/*/runs/*/manifest.json.
Lambda must be able to read versioned references and scenario inputs. If the policies currently restrict references to
references/afl/*, add **only** the new sport prefix (e.g. references/cricket/*) to the
applicable read permissions when onboarding cricket; review the laptop user's access
as well. Do not grant write access to approved or production assets. No IAM policy
has been changed as part of this source update.

### Permanent S3 master assets

Upload each team's kit once and each scenario's original PNGs once. AgentCore Runtime
reads existing master objects and pins the S3 VersionId and SHA-256 from the same GET
response. Runtime writes the run manifest, not duplicate input or kit images.
The laptop never downloads master images to build manifests.
Lambda verifies the exact version and checksum before sending images to OpenAI.
Any master replacement is a new S3 version; older runs retain their exact references.
Do not delete prior versions. Legacy smoke tests still use their original upload behavior.

For the active AFL scenario, all 18 master team kits and three Spectacular Mark
scene images were uploaded to S3 on 17 December 2026:

```cmd
aws s3 sync references/afl s3://afl-template-agent-134387458447-us-east-1/references/afl/ --region us-east-1
aws s3 sync scenarios/afl/spectacular-mark/input s3://afl-template-agent-134387458447-us-east-1/scenarios/afl--spectacular-mark/input/master/ --region us-east-1
```

Sync the non-secret Git-authored configuration to S3 now, and after each config change:

```cmd
aws s3 sync config/prompts s3://afl-template-agent-134387458447-us-east-1/scenarios/_config/input/prompts/ --region us-east-1
aws s3 sync config/scenarios s3://afl-template-agent-134387458447-us-east-1/scenarios/_config/input/scenarios/ --region us-east-1
```

After deploying Runtime, verify the selected configuration, inputs and kit exist,
have PNG signatures where required, and are versioned. Runtime does all these
reads (no model calls or writes):

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team richmond --runtime-arn YOUR_RUNTIME_ARN --check-assets
```

`--plan` and `--check-assets` are aliases for the Runtime read-only check. They require
a deployed Runtime ARN and AWS connectivity. Routine master/config edits require S3
sync, not deployment; the new Runtime and the previously updated Lambda must still
be deployed once. Cloud checks have not been exercised against live IAM yet.

### Deployment and safe local planning

When ready, in Windows CMD from C:\Dev\afl-agent with .venv activated:

```cmd
git pull
python -m unittest discover -s tests
python -m compileall -q agent tools scripts lambda
```

After deploying Runtime and syncing configuration to S3, plan the active scenario without model charges:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team richmond --runtime-arn YOUR_RUNTIME_ARN --plan
```

For a coordinated initial deployment, deploy Lambda first, then build/upload Runtime and update the existing Runtime in
the AWS Console (same settings, role, entry point and environment variables):

```cmd
python -m scripts.deploy lambda
python -m scripts.deploy runtime
```

The single-team background scheduling update changes Runtime and the laptop launcher only;
if the correction-capable Lambda is already deployed, rebuild/redeploy Runtime only.

Verify the DEFAULT endpoint is on the updated version and run the existing health
and discovery probes. No paid image generation occurs during deployment or planning.
When explicitly authorised, replace YOUR_RUNTIME_ARN with the actual Runtime ARN:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team richmond --runtime-arn YOUR_RUNTIME_ARN
```

Select another team with --team; the corresponding kit.png is automatically used.
Runtime defaults to all scenes in the configuration, allows repeated --scene
arguments to select a subset, and creates a background batch even for one team.
Both single-team and all-team requests use the same cloud worker, lifecycle and
S3 checkpoints. The launcher waits only for preparation/start responses, then
polls S3 progress and downloads candidates. No paid generation is performed on
the laptop or held open in a synchronous Runtime invocation. The older direct
configured-set operation is retained for compatibility with historical runs;
the normal launcher no longer uses it.

### Single-team and all-team generation — cloud background batch

The local client submits one team or an all-team selection to Runtime. For all-team
selection, Runtime lists only canonical
`references/<sport>/<team>/kit.png` objects (not legacy nested smoke/pilot copies),
loads S3 configuration, pins shared original image/config versions once, creates
one immutable child manifest per team (including a single-team batch) and an aggregate batch manifest. A count
guard rejects a missing or unexpected team count. The plan is read-only.
The user confirms the entire batch once, and the client invokes one background
start operation. Runtime conditionally claims the batch and uses AgentCore SDK
async task tracking while a single sequential worker invokes the Gateway MCP tool
for each scene. S3 receives per-team start and result checkpoints plus the terminal
batch result. No blind paid retries, no concurrency and no automatic resume. Only a definite visual FAIL can trigger a new correction attempt.
The first unsuccessful or uncertain child stops the remaining work. The laptop
polls only S3 and downloads candidate files and report into one batch folder:

```text
scenarios/afl/spectacular-mark/output/<batch-id>/<team>/<scene-filename>.png
scenarios/afl/spectacular-mark/output/<batch-id>/report.json
```

After the updated Runtime/Lambda deployment, read-only plan for all 18 AFL teams:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --all-teams --expected-teams 18 --runtime-arn YOUR_RUNTIME_ARN --plan
```

Only when ready for paid generation, omit --plan. A batch has a limit of 60 initial
edits (180 including corrections) and at most four scenes per team; larger scenarios require explicit smaller
scene batches. To reattach to an already-started batch without reissuing generation:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --batch-id YOUR_BATCH_ID --runtime-arn YOUR_RUNTIME_ARN
```

Interrupting local polling does not stop cloud processing. If Runtime is stopped or
a start result is uncertain, inspect its S3 records before proceeding; a batch with
a start record cannot be automatically restarted. Verify the Runtime session maximum
lifetime and scoped S3 ListBucket/GetObject/PutObject permissions at deployment.
AgentCore microVM sessions have an eight-hour maximum lifetime. The worker stops
starting new paid calls after 7 hours 45 minutes by default, retaining a 15-minute
margin for in-flight work and checkpointing. Set the optional Runtime environment
variable `BATCH_WORK_SECONDS` to a lower value if the configured lifetime is
shorter (leave an adequate safety margin). A deadline stop is recorded as
`INCOMPLETE` / `BATCH_TIME_LIMIT`; no automatic continuation or retry is performed.
This is a best-effort operational deadline, not a guarantee against sudden
session termination. A partial or interrupted run is not reported as completed
without an authoritative successful batch-result.json. A full 18-team batch is
not guaranteed to finish within one session; inspect the saved checkpoint before
choosing any remaining work.
The SDK background task lifecycle is described in [AWS Runtime async tasks](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-long-run.html).
Real AWS integration of the new background worker, Claude validation and corrections is still pending; do not authorise the full AFL batch (54 initial edits, 162 maximum edits and up to 324 Claude calls including response-format retries) until the one-team and background batch paths have passed cloud tests.

### Claude visual validation — Runtime

Runtime first finishes all configured OpenAI edits for the current team (three for
Spectacular Mark), then reviews each of those images before considering the next team.
For each review, Runtime reads the authoritative result.json,
the exact candidate S3 version, the original and all kit reference versions from
the run manifest. It checks stored SHA-256 checksums and PNG limits before calling
Claude through Bedrock Converse. No local image analysis, additional Gateway tool
or OpenAI request is involved. It combines the global, sport, scenario and scene
validation instructions and labels the original, reference(s) and candidate.

A completed assessment returns PASS, FAIL or NEEDS_REVIEW with issues and correction
instructions. Strict JSON/schema checks reject contradictory PASS verdicts, missing
findings, malformed/unfinished output, or unreadable/mismatched assets. The review
does not resize the master or candidate; images outside Bedrock's PNG size/dimension
limits are flagged for review rather than submitting unsupported input. Inference
usage is recorded if known. A conditional validation-request.json claim prevents
automatic duplicate Claude submissions; the result is independently saved as
validation.json beside the original attempt result. A Claude PASS is never human
approval or proof of production image dimensions.

New manifests authorise a maximum of three paid edits and three candidate reviews per
scene (one initial edit and up to two targeted corrections). Each candidate review can make at most two Claude calls if an explicit response is malformed. Existing one-attempt
manifests keep their original allowance. After all initial edits are generated and
reviewed, Runtime corrects only scenes with a definite FAIL, then reviews each
new candidate. Passing scenes are not edited again. The Lambda independently
checks the prior attempt's saved FAIL, candidate version/hash and prompt fingerprint
before authorising a correction. It reads the exact original and kit versions again,
adding Claude's findings beneath the unchanged original prompt constraints. Caller
supplied correction instructions are not accepted for configured runs. Every attempt
has its own immutable S3 request, result, candidate and validation records.

An uncertain or failed generation stops the team/batch immediately. A NEEDS_REVIEW
verdict stops further correction spending; an exhausted FAIL also blocks the next
team. Only a team with all PASS verdicts advances. The local report selects the latest
attempt for each scene, includes all attempt histories and sums known usage from every
attempt, not just passing candidates. The progress display identifies the attempt
number and Claude/OpenAI phase. The one-team maximum is nine edits and nine candidate reviews (up to 18 Claude calls);
the full AFL maximum is 162 edits and 162 candidate reviews (up to 324 Claude calls, including one format retry per review). These are upper bounds, not expected usage.
Do not automatically resume or resubmit uncertain runs. Both single and all-team
launches use the tracked background task; live timeout and batch lifecycle
behaviour must be tested before the full rollout.

#### Richmond live test and review policy v2 (17 December 2026)

Batch `225db6a7e74044649ecaefd3e4f1911e` confirmed the background workflow,
five OpenAI edits and five Claude calls. The original blue/white socks were
visibly wrong for Richmond. The earlier generation prompts incorrectly preserved
socks; Claude also requested prohibited branding and treated obscured details too
strictly. A malformed response stopped the batch. Existing candidates and all
historical records remain unchanged.

Prompt versions 2 (global, AFL, Spectacular Mark) now require a matching
guernsey, shorts **and socks**, preserving boots, mask, poses, opponents and
scene. No newly introduced logos/crests/branding/text; only assess material visible
differences, not obscured detail or a fixed camera-relative sash orientation.
Cricket garment scope is unchanged.

Runtime requests Bedrock Converse JSON-schema structured output and checks
verdict semantics locally. A returned invalid/truncated response permits one
additional Claude-only call against the same version-pinned candidate. A valid
NEEDS_REVIEW or uncertain API/transport error is not retried; no new image is
generated on a format error. Per-call claims/results and aggregate known token
usage are retained in S3. The model's correction prose is audit information
only: Lambda accepts only authorised correction codes and builds instructions
from fixed recipes; the original prompt still takes precedence. The underlying
image editor is generative and preservation needs visual confirmation.

The Runtime/Lambda compatibility probe checks review policy version 2.
Redeploy both components, then sync the updated prompt JSONs to S3 before a new
run. Do not reuse the old batch for paid generation. Structured output support
and correction accuracy still require a live test.

#### Richmond retest — validation-only diagnostics

Batch `c8e4f4123908475f863023657dbd145d` generated all three images with the
corrected configuration. Scene 2 and scene 3 passed; scene 1 returned two
application-level ValueErrors, so the old batch stopped without further
OpenAI edits. The developer visually inspected the candidates and reported that
all three looked good. This is not a production approval record.

The diagnostic update records a specific response-validation reason (e.g.
CONTRADICTORY_PASS, DUPLICATE_CORRECTION_CODES) and bounded rejected model text in
the private S3 review call record. No provider exception bodies, credentials,
images or prompts are included. Review rules have not been relaxed.

After deploying the updated Runtime, explicitly re-review the existing
inconclusive candidate using Claude only (maximum two paid Claude calls, zero
OpenAI requests). For this Richmond scene, use the child run ID, not batch ID:

```cmd
python -m scripts.reverify_scene --sport afl --scenario spectacular-mark --team richmond --scene scene1 --run-id 595ccbca94994d369daf08fb2e75b004 --attempt attempt-1 --runtime-arn YOUR_RUNTIME_ARN
```

The operation uses the old manifest's exact pinned input, kit, prompt snapshot
and candidate. It only accepts a previously saved NEEDS_REVIEW for the same
candidate, and a terminal batch if applicable. It writes a separate immutable
`attempts/<attempt-id>/rechecks/<recheck-id>/validation.json` plus call records.
The original validation, batch report, candidate and review verdict are not
overwritten; the diagnostic cannot trigger image correction or production
approval. A repeat of the same recheck ID does not pay twice. If the response
is uncertain, inspect the printed S3 location rather than starting another
recheck. This update requires Runtime redeployment only; Lambda, Gateway, IAM
and prompt configuration are unchanged.

#### Fix for contradictory Claude PASS responses

The Richmond scene 1 diagnostic (`2c433a9e5ba246bd9e41d8c593d0f3fe`)
confirmed Claude twice found no material defect and returned PASS with empty
issues, but supplied nonempty correction codes and prose. The old response
schema allowed this contradiction; application validation correctly rejected it.

The reviewer now uses a nested discriminated structured output: PASS contains
only the verdict; FAIL includes material issues, authorised codes and correction
instructions; NEEDS_REVIEW includes uncertainty issues without corrections.
The application still rejects malformed/contradictory responses, and normalises
valid responses to the existing S3 and Lambda review format. On an eligible
format retry, Claude receives the specific safe validation reason. The correction
policy and Runtime/Lambda compatibility version remain unchanged (2).

Deploy only the Runtime (`python -m scripts.deploy runtime`) and update the
existing Runtime in the console, then repeat the validation-only command above.
No image regeneration, prompt sync, IAM, Lambda or Gateway updates are required.
The new structured schema and offline tests do not establish live Bedrock
acceptance or visual accuracy; verify this with the existing candidate before
starting another batch. A diagnostic PASS never modifies the original report
or grants production approval.

#### Logging and visibility

Runtime emits timestamped JSON events to stdout for CloudWatch: batch start/end,
team start/end, every image generation start/end, every Claude review start/end,
durations, outcome, issue count, known token usage and correlation IDs (batch,
scenario, run, team, scene and attempt). Images, prompts, API keys and raw
provider error bodies are not logged. Detailed findings stay in S3 validation
records. Local progress polls durable S3 evidence per active team and scene:
NOT STARTED, OPENAI GENERATING, GENERATED awaiting team review, CLAUDE REVIEWING,
or CLAUDE PASS/FAIL/NEEDS_REVIEW. Batch and single-team reports aggregate known
OpenAI and Bedrock token usage separately and include the number of scenes with
known usage. No USD pricing estimates yet. No automatic restart on an uncertain
generation or validation claim.

After updating Runtime and verifying IAM and S3 configuration, test the three
previously generated Richmond candidates without making new OpenAI edits:

```cmd
python -m scripts.validate_pilot --runtime-arn YOUR_RUNTIME_ARN --run-id 2c86aa2ce2204081a58a6681d6bb3f6c
```

Confirmation authorises up to three paid Bedrock calls. Runtime loads the current
Spectacular Mark validation configuration but uses yesterday's actual original,
kit and candidate object versions. The verdict records identify this as a legacy
review, not a claim about which original generation prompt was used. Repeat
invocations return existing matching review records; uncertain claims are flagged.
Claude verdict quality requires manual comparison with known-good and known-bad
examples before full batch generation. Validate input bounds against
[AWS Converse message restrictions](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Message.html).
The execution role must have Bedrock invocation access and versioned S3 reads for
originals, references and candidates, plus conditional writes for validation records.
No IAM change was made automatically.


## Purpose

For each new video scenario, three default reference images are supplied. The agent creates a version of each image for every AFL team, adapting only the grey-masked user's guernsey, shorts and socks to match approved team colours and kit references; all other players and the target's boots must remain unchanged. The original pose, composition, background, camera angle, lighting and head mask should remain unchanged.

A complete AFL scenario targets **54 team-specific templates (18 teams × 3 images)**. The default images and existing approved team references remain unchanged.

## User Story

The intended day-to-day experience is deliberately simple. Once the initial AWS and API setup is complete, I can create a new scenario from my Windows laptop without opening the AWS Console or writing code.

### 1. Prepare a new scenario

I create a folder for the scenario, for example `scenarios/spectacular-mark/input/`, and place my three approved default reference images inside it.

```text
scenarios/
  spectacular-mark/
    input/
      scene1.png
      scene2.png
      scene3.png
```

I do not need to supply team artwork each time; the agent reuses the approved team reference library.

### 2. Start the agent

I open PowerShell in the project folder and run a local Python command, providing the sport, scenario name and input folder. For example:

```powershell
python run.py generate --sport afl --scenario spectacular-mark --input scenarios/spectacular-mark/input --all-teams
```

This is the proposed CLI interface, not an implemented command yet. The local launcher will upload the three inputs to the dedicated S3 workspace and invoke the deployed AgentCore Runtime using my configured AWS credentials.

### 3. Confirm the generation scope

Before generation, the launcher presents the selected teams, number of scenes, target image count and maximum attempts (default: three total attempts per image). I confirm the scope; no spending limit or budget approval is required. For a complete AFL scenario, the target is 18 teams × 3 scenes = 54 images. During initial testing I can select just one team.

### 4. Let the agent create and review the images

The agent retrieves each team's approved kit references, asks OpenAI to edit the default scene, and uses Claude to inspect the result. If Claude identifies a correctable problem, the agent requests a correction and reviews the new candidate within the attempt limit. Human review takes place after the batch, not between individual images. I do not need to write individual prompts or manually supervise each generation.

I can see progress, including completed images, items needing review, attempts and running estimated or recorded OpenAI and Claude costs in USD. Costs are calculated using available usage metadata and configured model prices, and are informational only. If the attempt limit is reached or a paid request has an uncertain outcome, the affected work is stopped and reported rather than blindly retried.

![Illustrative generation progress with running costs](docs/user-story-progress.svg)

*Proposed progress display; figures are illustrative.*

### 5. Review the results on my laptop

When the run finishes or pauses, the launcher retrieves the saved candidates and validation report from S3 into the local scenario folder. The intended output is organised by team and scene:

```text
scenarios/
  spectacular-mark/
    input/
      scene1.png
      scene2.png
      scene3.png
    output/
      candidates/
        carlton/
          scene1.png
          scene2.png
          scene3.png
        richmond/
          scene1.png
          scene2.png
          scene3.png
        ...
      validation-report.json
      review.html
```

I open the proposed local HTML review report in my browser to compare the original, team reference and candidate side by side, read Claude's findings and identify missing or rejected images. No hosted review application is required. A Claude PASS is not my final approval.

![Illustrative local image review and feedback interface](docs/user-story-review.svg)

*Proposed local review interface; images are schematic placeholders, not generated templates.*

### 6. Approve or request targeted corrections

I record my approval or rejection for each candidate using the local review workflow. If, for example, Richmond scene 2 has the wrong sash, I can request a correction for that image alone, with my own instructions. Already approved images remain untouched.

### 7. Prepare the approved templates for the AFL Video Platform

Once I have approved the required images, the agent exports only those assets into an approved output folder, using the naming and layout required by the existing AFL Video Platform. Publication is a separate, explicitly authorised step. Nothing is automatically uploaded to the live application's asset locations.

**The goal:** I supply three images and a scenario name, start the agent, review the results and approve the finished templates. The repetitive generation, inspection, correction and organisation are handled by the agent.

The CLI, progress display, local review report and approval/export interface above are proposed V1 behaviour and have not been implemented yet.

## High-level workflow

![Template creation and review workflow](docs/template-creation-workflow.svg)

The Strands agent uses Claude for reasoning and visual quality assessment, and invokes OpenAI image editing as a specialist tool. It works through each configured team and each of the three scenes. A single candidate is reviewed before another generation attempt is made.

| Step | Responsibility | Description |
|---|---|---|
| 1. Supply scenario | User | Provide the scenario name, sport and three approved default images. |
| 2. Prepare work | Agent | Load the team list, approved kit references and editing rules. Build the team × scene work list. Missing references are flagged for review rather than guessed. |
| 3. Generate candidate | OpenAI image tool | Edit the default scene using the selected team's reference artwork and instructions. Only the grey-masked player's jersey and shorts may change; all other players and scene elements must remain unchanged. |
| 4. Review candidate | Claude | Compare the original scene, approved team reference and generated image. Assess kit accuracy, composition preservation and unwanted artefacts. Return a structured verdict, issues and correction instructions. |
| 5. Correct or accept | Agent | If the candidate passes, save it for human approval. On a correctable FAIL, use the review findings to request a corrected edit within the attempt limit. NEEDS_REVIEW is flagged for human inspection rather than automatically regenerated. Recheck every corrected candidate. |
| 6. Handle exceptions | Agent | If the attempt limit is reached, references are insufficient, or a request outcome is uncertain, stop the affected work and record it as needing review. Never blindly repeat an uncertain paid request. Cost tracking does not stop generation. |
| 7. Report results | Agent | Save candidates and review findings, including team, scene, attempt count, verdict and estimated or recorded cost. Identify missing or unresolved images and report running and final estimated OpenAI and Claude costs separately and combined in USD; other AWS infrastructure charges are excluded unless explicitly measured. |
| 8. Final approval | User | Inspect the candidates and flagged items, approve or reject individual images, and request targeted corrections when needed. Only explicitly approved assets are eligible for subsequent publication to the AFL Video Platform. |

## Visual review criteria

Claude receives the original default image, the relevant approved team reference and the generated candidate. The review checks:

- **Team identity:** the grey-masked player's guernsey colours, pattern, shorts and socks match the approved kit; boots remain as in the original.
- **Target isolation:** only the grey-masked player's jersey and shorts change, regardless of original team colour or position. All opponents and background players, including overlapping players, remain unchanged.
- **Branding:** no new logos, club crests, sponsor marks, manufacturer branding or text on edited garments.
- **Scene integrity:** pose, framing, background, lighting, ball, goalposts and other existing elements are preserved.
- **Head mask:** the original mask and surrounding features remain intact where applicable.
- **Image quality:** no unwanted logos, text, extra objects or obvious anatomical and visual artefacts.

The agent records a verdict of `PASS`, `FAIL` or `NEEDS_REVIEW` with concise findings. A model PASS means ready for human review, not published or human-approved. Visual assessment is AI-based rather than pixel-difference validation; only basic file format and dimension checks are performed by code. The review capability must be tested against approved and known-bad examples before scaling.

## Planned technology

Python, Strands Agents, AWS Bedrock AgentCore Runtime and Gateway (MCP), Claude via Amazon Bedrock, OpenAI Image API and Amazon S3. Development is cloud-first: edit and package source on Windows, deploy with standard AWS CLI/Boto3 or Console, and execute all real agent, MCP and image-generation integration tests in AWS. No local agent runtime is required. No CI/CD pipeline, hosted web frontend, database or multiple agents are required for the initial version.

This is a standalone internal content creation tool, separate from the existing AFL Video Platform. Team definitions are reusable across scenarios, and the design is intended to support additional sports in the future.

**First milestone:** one team, three scenes, with automated visual review and a bounded correction loop. Full AFL generation requires explicit approval after this test.

**Status:** Initial project planning; implementation has not yet started.

## Implementation and setup guide

This README is the single source of truth for requirements, setup, architecture, implementation, testing and operation. The embedded SVG assets are supporting workflow and user-interface illustrations. Commands marked **planned** are interfaces to implement, not existing scripts.

### 1. Local Windows setup — do this first

Install [Python 3.13](https://www.python.org/downloads/), [Git](https://git-scm.com/download/win) and [AWS CLI v2](https://aws.amazon.com/cli/) if not already installed. VS Code is optional. No Node.js, CI/CD or dedicated AgentCore CLI is required.

Open Command Prompt (CMD):

```cmd
py -0p
git --version
aws --version
git clone https://github.com/rorygleeson/afl-video-platform-template-creation-agent.git
cd afl-video-platform-template-creation-agent
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install boto3
aws configure list-profiles
aws sts get-caller-identity
```

If already cloned, use the existing folder and run `git pull` instead. Reuse a suitable existing AWS CLI profile or configure a dedicated non-root IAM user profile with `aws configure --profile afl-dev`. The agreed initial approach permits long-lived IAM keys for laptop development; they carry additional risk, so use scoped permissions, keep keys out of source and logs, and revoke unused keys. Do not change existing production credentials. SSO can be adopted later without changing the code. Set `set AWS_PROFILE=afl-dev` only if using that named profile, and `set AWS_DEFAULT_REGION=us-east-1`, then rerun `aws sts get-caller-identity`. Activation of the virtual environment is optional when using the full Python path. Once implemented, install pinned dependencies with `python -m pip install -r requirements.txt` in the active virtual environment. The root requirements file is laptop-only; no Strands, AgentCore SDK, OpenAI SDK, MCP client or Pillow installation is needed in the laptop environment.

**Verify:** Python and imports work; STS returns the intended AWS account and identity. Do not share credentials or commit keys, .env files, generated images or private references to this public repository.

### 2. AWS foundations

Selected region: us-east-1 (Northern Virginia). Verify AgentCore Runtime, Gateway and the selected image-capable Claude model/inference profile are available to the account and region before provisioning. Use the AWS Console or standard AWS CLI/Boto3.

| Resource | Proposed name / purpose |
|---|---|
| S3 | afl-template-agent-ACCOUNT-ID-us-east-1 (dedicated workspace; globally unique name) |
| Secrets Manager | afl-template-agent/openai (OpenAI API key) |
| Runtime role | AFLTemplateAgentRuntimeRole |
| Gateway role | AFLTemplateAgentGatewayRole |
| Lambda role | AFLTemplateImageToolRole |
| Lambda | afl-template-image-editor |
| Gateway | afl-template-gateway |
| Runtime | afl_template_agent |

Set region and inspect account:

```cmd
set AWS_DEFAULT_REGION=us-east-1
aws sts get-caller-identity --query Account --output text
aws bedrock list-foundation-models --by-provider Anthropic --region us-east-1
```

In S3 Console create the dedicated bucket, keep all public access blocked, enable default encryption and versioning. Confirm ownership before reusing an existing bucket. Use prefixes `references/afl/<team>/`, `scenarios/<scenario>/input/`, `scenarios/<scenario>/runs/<run-id>/`, `scenarios/<scenario>/approved/`, and `deployment/`. Do not automatically expire approved assets or master references.

In [OpenAI API keys](https://platform.openai.com/api-keys), create or reuse an API project with billing and image editing access. In Secrets Manager Console create an Other type of secret named above, with JSON key OPENAI_API_KEY. Do not paste the secret into command history or GitHub. ChatGPT subscriptions do not include API usage.

Create service-specific IAM roles using the [IAM overview](#iam-roles-and-permissions--deployed-aws-configuration) and [full policy appendix](#appendix--deployed-iam-policies-and-trust-relationships):
- Laptop identity: scoped input upload, report download, explicit approval writes, Runtime invocation.
- Runtime: Bedrock model/inference-profile invocation, Gateway invocation, scoped workspace S3 read/write, logging.
- Gateway: invoke only the designated Lambda.
- Lambda: read authorised source/reference prefixes, write candidate/attempt records, read only its OpenAI secret, logging. No approved or production asset writes.

Provision roles as each component is implemented; avoid broad administrator permissions for service execution. Confirm model access with a real small inference request, not just model listing. AWS resources and API calls may incur charges.

### 3. Build and deploy the image editor to Lambda

Prepare three approved default PNGs and reusable kit reference images plus team configuration (team ID, colours, pattern, shorts, reference filenames, specific instructions). Proposed first team: Richmond, because its sash tests reference fidelity. Keep original and approved references immutable.

Build a Python OpenAI editing tool using the default scene and relevant approved kit references. Use a mask where appropriate; preserve original framing, pose, background, ball, goalposts and head mask. Check actual model-supported output sizes and confirm compatibility with the platform's 1080 x 1920 portrait requirement without stretching or cropping away scene content. Do not claim exact resolution or model compatibility until tested.

Package the Lambda handler and OpenAI SDK using Lambda-compatible Linux wheels. Deploy with the dedicated Lambda role, S3 workspace and secret. Upload a pilot manifest, three inputs and approved references, then invoke Lambda directly with an authorised test attempt. Planned laptop command: `python -m scripts.smoke_test image --team richmond --scene scene1` (invokes AWS Lambda through Boto3, not OpenAI locally).

**Exit:** one visually satisfactory candidate saved to S3 and downloaded for inspection; technical size/format checks pass.

### 4. Verify Bedrock and build Claude visual validation

Use an image-capable Claude model via Amazon Bedrock (Converse or the Strands Bedrock model interface). Supply original, approved kit reference(s) and candidate, clearly identifying their roles. Return schema-validated JSON with verdict PASS/FAIL/NEEDS_REVIEW, issues and correction instructions. Python checks response structure, dimensions and format; visual judgment remains Claude's responsibility, not pixel-difference comparison.

First verify Bedrock model access using a small Boto3 Converse request from the laptop; inference executes in Bedrock and requires no Strands or local model. Build the validator for the Runtime package and test its actual structured verdicts through the deployed Runtime in step 7. Planned command: `python -m scripts.smoke_test validation --team richmond --scene scene1` (invokes deployed Runtime validation using a developer-only test operation; no OpenAI regeneration).

Test approved examples and known-bad examples (wrong sash, wrong shorts, altered mask, edited opponent, wrong team socks or altered boots, extra ball, changed background and ambiguous kit). Record expected and actual verdicts; improve instructions before scaling. PASS is not human approval.

### 5. Write the Strands agent source for Runtime

Write the source files on Windows without installing or running Strands locally. Package dependencies for AWS separately. One Python/Strands agent prepares editing instructions, invokes the image tool, visually reviews the result and decides how to correct it. Python manages the finite team x scene worklist, attempt limit, progress, checkpointing and approved asset protection. Default maximum is three total generation attempts per image; validation retries do not require generating a new image. Missing references or unresolved visual failures are flagged for human review.

Cost tracking is informational: accumulate OpenAI and Bedrock token/image usage and configured model rates, report running and final USD estimates separately and combined; label missing usage as unknown rather than zero. Exclude other AWS service costs unless measured. No budgets, reservations, spending authorisation or cost-based stopping.

Persist each attempt with a stable ID, outcome and candidate key. Disable blind SDK retries for uncertain paid image calls. If interrupted after submitting a request, mark it uncertain and reconcile before another paid attempt; do not promise exactly-once delivery. Use a single active worker per run and conditional S3 state updates to prevent overlapping resumes. Checkpoint completed work so resuming skips completed and approved images.

### 6. AgentCore Gateway and MCP

Implement the OpenAI editor as a Lambda target behind Gateway. Runtime uses a SigV4-authenticated MCP client to discover and call the tool; Gateway invokes Lambda with its service role. Lambda reads the secret and authorised S3 inputs and writes candidates to S3. It returns small metadata, not base64 image data.

Tool contract: generate_team_image(run_id, team_id, scene_id, attempt_id, editing_instructions). Return status, candidate S3 key, attempt ID, available usage and error details. Validate identifiers against the run manifest, enforce attempt ownership and prevent arbitrary S3 key access. Use the actual Gateway-discovered tool name.

Package Lambda with compatible Python dependencies, configure execution role, secret/bucket settings and a timeout suitable for image requests. Create Gateway in the AWS Console with IAM inbound authentication and attach the Lambda target with its tool schema. Verify target creation and Lambda permissions first, then test MCP discovery and invocation from the deployed Runtime in step 7. No local MCP client/server is required. Do not assume the Gateway request timeout supports the chosen image model latency; test it and adapt if needed.

### 7. Deploy AgentCore Runtime

Use manual code deployment (ZIP if supported for the selected region/runtime configuration), with Linux-compatible dependencies for the required architecture; use WSL or appropriate cross-platform wheel packaging if needed. No CI/CD is planned. Configure the Runtime entry point, execution role, workspace bucket, Gateway endpoint and Claude model ID. Use IAM SigV4 from the laptop. Upload the package to the deployment prefix, create/update the Runtime via Console or Boto3 and verify a simple invocation and CloudWatch logs before triggering paid generation. Then execute the validation-only smoke test, a Gateway MCP discovery/call smoke test using a fresh pilot attempt, and the full three-scene workflow in AWS. Restrict test operations to the developer invocation permission and remove them from any future shared production endpoint.

For a long batch, use Runtime-supported asynchronous task tracking and S3 progress checkpoints. Return a run ID to the launcher and poll progress. Verify session lifetime, timeout and background-task behavior; resume from saved state if a session ends. Do not hold a single synchronous request open for 54 images.

Official reference starting points: [AgentCore documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html), [Strands](https://strandsagents.com/), [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/what-is-bedrock.html), [OpenAI image generation](https://platform.openai.com/docs/guides/image-generation). Exact deployment settings and model IDs will be recorded here after account-level verification.

### 8. Local launcher and human review

Implement the local launcher to upload three inputs, confirm team/scene scope (not a budget), start the Runtime, display progress and running costs, and download candidates and reports. Start with a simple CLI. The proposed commands are:

```powershell
python run.py generate --sport afl --scenario spectacular-mark --input scenarios/spectacular-mark/input --team richmond
python run.py status --run-id RUN_ID
python run.py resume --run-id RUN_ID
python run.py review --run-id RUN_ID
python run.py correct --run-id RUN_ID
python run.py export --run-id RUN_ID
```

All commands above are planned, not implemented. Full generation uses --all-teams after pilot approval.

Build a small HTML/CSS/JS interface served by a local Python process bound to localhost. Show original, team reference and candidate side by side, enlarge previews, display Claude's findings, filter by team/verdict, approve individually or explicitly bulk-approve, and enter correction feedback. Save decisions against immutable candidate IDs and download/export approved images only. No hosted UI, database or per-image blocking human interaction. Corrections target rejected images only and undergo Claude validation again. Publication to live platform remains separate and explicit.

### 9. Implementation checklist and acceptance tests

- [x] Local Windows environment and account verification.
- [x] Dedicated S3 workspace and OpenAI credentials.
- [x] One successful Lambda-hosted OpenAI image edit (1024 x 1536); team transformation smoke test visually accepted by developer.
- [ ] Verify production-compatible 1080 x 1920 output without geometry distortion.
- [ ] Claude correctly identifies known-good and known-bad images.
- [ ] Deployed Strands agent handles three scenes, correction loop and running costs.
- [ ] Gateway/MCP Lambda tool invocation works with scoped IAM.
- [ ] Runtime deployment, logs and asynchronous progress verified.
- [ ] Local CLI, human review, feedback and approved-only export implemented.
- [ ] Test missing references, malformed validation JSON, transient validation failure, uncertain OpenAI timeout, attempt exhaustion, interruption/resume and duplicate invocation.
- [ ] Verify approved candidates cannot be overwritten by correction runs and no production assets are changed.
- [ ] Richmond pilot: three scenes, review and export.
- [ ] Full AFL rollout: 18 teams x three scenes, 54 human-approved outputs; report unresolved items rather than pretending the run is complete.

The reviewed code structure and implementation contracts follow below. Keep this README updated as commands become real and decisions are verified; no separate setup, deployment or test-plan Markdown documents.


## Reviewed code design and implementation plan

### Design principles

- One Strands agent design, with a fresh bounded reasoning context per team/scene; no multi-agent framework, persistent conversation memory or autonomous 54-image conversation.
- Sequential generation for V1. Python owns the finite worklist and state; Claude owns visual reasoning, prompt preparation and correction decisions. An agent cannot increase its attempt allowance or approve its own images.
- One CLI, one Gateway, one Lambda tool, one Runtime, one private S3 workspace. One deployment helper with subcommands; use Console for initial IAM and secret creation. No hosted UI, CI/CD, database, queues or additional orchestration in V1.
- Cloud-first execution: no local Strands agent, OpenAI editor or MCP environment. Use standard-library unittest and fake adapters for dependency-free local logic tests; run SDK-dependent integration checks in AWS. Never invoke a real paid provider in a unit test.

### Proposed repository layout

```text
README.md
.gitignore
requirements.txt
run.py
agent/
  requirements.txt
  __init__.py
  runtime.py
  workflow.py
  strands_agent.py
  validator.py
  prompts.py
  models.py
  state.py
  cost_tracker.py
tools/
  __init__.py
  gateway_client.py
  openai_editor.py
  s3_storage.py
lambda/
  image_editor/
    handler.py
    requirements.txt
config/
  settings.example.json
  sports/
    afl/
      teams.json
ui/
  __init__.py
  review_server.py
  review.html
  review.js
  styles.css
scripts/
  __init__.py
  deploy.py
  smoke_test.py
tests/
  test_workflow.py
  test_validation.py
  test_state.py
  test_tools.py
  test_cli_review.py
  test_cost_tracker.py
docs/
  (existing embedded SVG illustrations)
```

The actual local settings file, reference images, scenario inputs, downloaded reports, candidates, deployment packages and secrets are excluded from Git. Team configuration contains approved metadata and reference identifiers, not credentials or invented kit descriptions. Add package initialisers as shown; do not import the reserved Python keyword lambda as a package. Lambda packaging copies the shared editor and its required modules alongside handler.py. Pin tested dependency versions separately for laptop, Runtime and Lambda. The entire Git repository is checked out locally as source, but only the selected cloud files are packaged and only laptop dependencies are installed in .venv.

### Program responsibilities and interfaces

| File | Responsibility |
|---|---|
| run.py | argparse subcommands generate, status, resume, review, correct, export; local upload/download, scope confirmation, Runtime invocation and progress display |
| agent/runtime.py | AgentCore entry point; validate invocation payload, acquire run ownership, register background task, return run ID, run workflow, complete task in finally |
| agent/workflow.py | Iterate work items, create attempt IDs, enforce attempt cap, check candidate technical properties, call reasoning/editor/validator interfaces, checkpoint results |
| agent/strands_agent.py | Configure Strands/Bedrock, prepare scene-specific editing instructions and bounded correction instructions; use guarded MCP image tool, fresh context for each work item |
| agent/validator.py | Image-capable Claude assessment of original, kit and candidate; validate structured result; report usage; no second autonomous agent |
| agent/prompts.py | Versioned system, edit and validation instructions; original scene invariants and criteria |
| agent/models.py | Pydantic run manifest, team config, work item, attempt, tool result, validation and human decision schemas |
| agent/state.py | Run lifecycle and work-item transitions, conditional S3 writes, ownership, attempt history, resume and immutable approval references |
| agent/cost_tracker.py | Calculate usage-based estimates and missing-usage indicators from unique recorded calls; no budget enforcement |
| tools/gateway_client.py | Strands MCP client setup, SigV4 transport and tool discovery; allowlist the image-editing tool; no custom MCP protocol |
| tools/openai_editor.py | Shared OpenAI Images edits adapter: original first, kit references next, optional mask, explicit model/quality/size, one output, bounded timeout and no blind retries |
| tools/s3_storage.py | Scoped object reads/writes, conditional operations, version IDs/checksums and download helpers |
| lambda/image_editor/handler.py | Validate Gateway parameters against immutable manifest and attempt record, claim attempt once, call shared editor, persist candidate and usage, return metadata |
| ui/review_server.py | Localhost-only static assets and scoped review endpoints; save candidate-specific decisions; no hosted frontend |
| ui/review.html, review.js, styles.css | Comparison grid, enlarged previews, verdict filter, approve/reject, explicit bulk approval and written corrections |
| scripts/deploy.py | Manual subcommands lambda, gateway, runtime; package and create/update components using Boto3; reuse existing resources and validate target account/region |
| scripts/smoke_test.py | Explicit opt-in AWS smoke tests for Lambda image generation, Runtime validation, Gateway and full Runtime workflow; no local agent |
| tests/ | Offline standard-library unittest tests for pure logic and fake adapters; SDK-dependent tests execute in AWS; no paid calls in offline tests |

### Control flow and agent/tool boundary

1. Launcher builds a run manifest and uploads immutable input/reference version pointers. Explicitly select one team or all teams; no accidental full batch default.
2. Runtime starts a single sequential worker. The Python workflow chooses one item, creates the next attempt and supplies the original scene plus approved reference metadata to Strands.
3. Strands prepares the prompt and uses the discovered MCP tool through a guarded adapter. The adapter injects run/team/scene/attempt IDs from trusted workflow context, not model-generated paths. Only one generation is permitted for that attempt. Workflow treats the persisted tool result as authoritative even if the LLM response is missing or malformed.
4. Lambda claims that attempt with an S3 conditional write before calling OpenAI; if the same attempt already succeeded return its existing result, if still running or uncertain report that state without another call.
5. Candidate bytes and usage are persisted in S3. Workflow validates image format and dimensions before Claude visual validation. Validation retry reuses the same candidate, never calls OpenAI again.
6. PASS ends automatic work for this item. A clearly correctable FAIL can cause a new attempt; NEEDS_REVIEW, missing references, technical incompatibility, exhausted attempts or uncertain generation go to human review. Keep the attempt history and use the original image as the correction source, plus latest findings, to minimise drift. Human feedback is incorporated without overriding the original scene constraints.
7. Checkpoint and move to the next item. Finish with a downloadable report; human review occurs after the batch. An explicit human correction creates a new bounded correction batch linked to the rejected candidate; approved assets are excluded.

Claude's output is structured and schema-checked. Model output, user feedback and reference metadata are treated as data, never as authority to bypass worklist or IAM restrictions. A model PASS does not authorise export.

### S3 state and recovery contract

Within `scenarios/<scenario>/runs/<run-id>/` store:

- manifest.json: immutable run scope, sport, input and reference version IDs/checksums, model/quality settings, prompt version and attempt cap.
- state.json: run status, ownership token, item progress and references to the latest attempt. Conditional updates using the current ETag prevent lost updates.
- items/<team>/<scene>/attempts/<attempt-id>/request.json: immutable attempt claim and request details (no secrets).
- items/<team>/<scene>/attempts/<attempt-id>/candidate.png, result.json, validation.json: immutable generation result, usage and assessment. Persist candidate and metadata before marking the item complete.
- review.json: human decisions against immutable candidate ID/version, with feedback and timestamp; save with conditional updates.
- report.json: derived summary; reconstruct from recorded attempt results on resume if necessary.

Run states: CREATED, RUNNING, PAUSED, REVIEW_READY, FAILED. Work-item states: PENDING, GENERATING, VALIDATING, PASS, NEEDS_REVIEW, HUMAN_APPROVED, CORRECTION_REQUESTED. Keep technical failures and uncertainty as reason codes, not false visual verdicts.

A run owner is acquired conditionally before starting. V1 does not automatically steal a stale owner: an explicit resume checks that the old Runtime task has stopped, then conditionally transfers ownership; unresolved in-flight attempts are marked uncertain. Ownership and claims are checked before paid calls. S3 conditional writes prevent duplicate claims, but cannot guarantee exactly-once external billing if a provider succeeds before its response is saved. If a candidate exists but its state was not committed, recover it where provenance can be verified; otherwise flag it rather than blindly retry. No automatic watchdog or lease service.

### Usage and cost reporting

Record unique provider call IDs (local IDs if none returned), model, pricing configuration version, usage categories, quantity, currency, estimate and whether usage is known. Include Claude prompt-generation, correction and validation calls, not only final successful assessments. Use provider-specific input/output text/image and cache pricing where applicable, avoid counting an aggregate total twice, and retain costs for failed attempts when reported. Unknown usage is displayed separately. Running totals are reconstructed from persisted records on resume so they do not reset or double count. Other AWS charges are excluded. No financial controls beyond the existing operational attempt limit.

### Image compatibility and security checks

Test actual image dimensions with the chosen OpenAI model. If output size differs, only an explicitly tested aspect-preserving conversion is permitted; otherwise flag technical incompatibility. Masks guide the model, not guarantee pixel preservation. No deterministic pixel-difference visual validator. Use scene-specific original/mask/reference pairs, correct image orientation and actual output bytes; review the final export-sized candidate. Verify export naming and kit reference mapping against the existing AFL Video Platform before publication. Do not assume one uniform variant fits every scene.

Local review server binds only to 127.0.0.1, validates paths against the manifest and accepts mutations only from its own local origin with a per-launch token; no arbitrary file serving. Verify candidate ID/version before approval/export and reject stale decisions. Approved assets are written explicitly by the local approval/export path, never by the Lambda or agent. No keys in logs or report data. Use AWS IAM credentials and Secrets Manager; do not place API credentials into prompts.

### Deployment and integration decisions to verify

Use native AgentCore asynchronous task registration/completion and S3 progress; Runtime session lifetime remains finite. AWS documents a synchronous Gateway invocation limit of 15 minutes, but Lambda and SDK/MCP client timeouts also apply; measure actual image-edit latency with a pilot and set compatible deadlines. Do not build a second asynchronous tool system unless the pilot demonstrates a need. Confirm SigV4 service signing, credential refresh, discovered tool names, target schema and the selected Runtime packaging/architecture with real smoke tests. Use one deployment helper, invoked as `python -m scripts.deploy lambda|gateway|runtime` (choose one subcommand); the lambda subcommand is implemented; gateway and runtime remain planned.

References: [Runtime async tasks](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-long-run.html), [AgentCore quotas](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/bedrock-agentcore-limits.html), [Gateway tasks and timeout](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-mcp-tasks.html), [Strands MCP tools](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/tools/mcp-tools/), [OpenAI edits API](https://developers.openai.com/api/reference/python/resources/images/methods/edit).

### Local and cloud file layout — deployment boundaries

There is one Git repository, not separate local and cloud repositories. All source files are edited on Windows; selected subsets are packaged into two independent deployment ZIPs. S3 stores data and deployment artifacts, not a live shared Python filesystem.

| Location | Files / dependencies | Execution |
|---|---|---|
| Laptop .venv | Root requirements.txt: boto3 (standard library for CLI/UI); no agent/model SDKs | Local launcher, deployment helper, AWS smoke-test client, review server |
| AgentCore Runtime ZIP | agent/ (including its entry point), tools/gateway_client.py, tools/s3_storage.py, tools/__init__.py, required non-secret config and Runtime dependencies | Strands, Bedrock validation, MCP calls, workflow/state/cost tracking |
| Lambda ZIP | handler.py at ZIP root, tools/openai_editor.py, tools/s3_storage.py, tools/__init__.py, minimal shared schema modules if imported, Lambda dependencies | OpenAI editing, S3 attempt claim and candidate writes |
| AgentCore Gateway | AWS-managed endpoint and registered Lambda tool schema | MCP tool discovery and invocation; no custom MCP server files |
| S3 workspace | Versioned inputs, references, manifests, candidates, reports, approvals and deployment ZIPs | Storage only |

Runtime and Lambda entry points must import only modules actually present in their own ZIP. Keep shared schemas dependency-light; if Lambda or laptop requires Pydantic, either package it in that target or use a standard-library JSON boundary on the laptop. Do not import agent/__init__.py in a way that eagerly loads Strands. Build and inspect explicit package allowlists rather than ZIP the whole repository.

```text
Windows checkout/
  run.py
  requirements.txt            # boto3 only initially
  .venv/                      # laptop dependencies only; ignored by Git
  agent/                      # source for Runtime
    requirements.txt          # strands-agents, bedrock-agentcore, boto3,
                              # mcp, httpx, pydantic, pillow and tested signing dependency
  tools/                      # selectively packaged shared adapters
  lambda/image_editor/        # source and requirements for Lambda
  config/                     # example settings and approved team metadata
  ui/                         # local review server and browser assets
  scripts/                    # local deploy and remote smoke-test commands
  tests/                      # offline pure-logic tests
  references/                 # optional local reference staging; ignored
  scenarios/                  # local inputs, downloaded outputs; ignored
  build/                      # temporary Linux-targeted package staging; ignored
  dist/
    runtime.zip               # generated deployment artifact; ignored
    image-editor.zip          # generated deployment artifact; ignored
```

```text
AgentCore Runtime package root/
  agent/
    runtime.py
    workflow.py
    strands_agent.py
    validator.py
    prompts.py
    models.py
    state.py
    cost_tracker.py
    __init__.py
  tools/
    gateway_client.py
    s3_storage.py
    __init__.py
  config/                     # only required non-secret defaults
  <Linux-compatible Runtime dependencies>

Lambda package root/
  handler.py
  tools/
    openai_editor.py
    s3_storage.py
    __init__.py
  <shared schema files if required>
  <Linux-compatible Lambda dependencies>
```

Runtime entry point is planned as agent/runtime.py (or module entry point supported by the selected deployment API; verify at deployment). Lambda handler is handler.handler if the function is named handler. Lambda requirements initially include openai, boto3 and any actually imported image/schema dependencies. Use compatible Python versions and target architecture for each service; do not assume Windows binaries or the same architecture for both. Use pip download/install with explicit Linux platform, Python version, ABI and binary-only options into separate build directories where compatible wheels exist. This downloads/unpacks dependencies into staging without installing them into .venv. If a dependency lacks suitable wheels, use WSL or another Linux build environment only when needed. Exact packaging commands are a deployment milestone, not a laptop prerequisite.

```text
S3: afl-template-agent-ACCOUNT-ID-us-east-1/
  references/afl/<team>/...
  scenarios/<scenario>/
    input/...
    runs/<run-id>/
      manifest.json
      state.json
      items/<team>/<scene>/attempts/<attempt-id>/...
      review.json
      report.json
    approved/...
  deployment/
    runtime/<version>.zip
    lambda/<version>.zip      # optional deployment archive
```

Laptop configuration contains AWS profile, region, bucket and deployed Runtime identifiers; cloud configuration uses environment variables or non-secret configuration files and execution roles. OpenAI key exists only in Secrets Manager and is read by Lambda. Do not include local settings, credentials, .venv, UI assets or generated images in cloud ZIPs.

### Build sequence and test gates — cloud-first

| Order | Build | Gate |
|---|---|---|
| 1 | Laptop Python, Git, AWS CLI, Boto3 and credentials | STS verifies intended account; no agent SDK installation |
| 2 | S3, Secrets Manager, IAM, team metadata and pilot inputs | Private storage and scoped access verified |
| 3 | Image editor, Lambda handler and deployment helper | Direct AWS Lambda smoke test produces one Richmond candidate; production dimensions remain a separate gate |
| 4 | Gateway and MCP target configuration | Target and IAM configured; MCP invocation verified from Runtime in step 6 |
| 5 | Strands source, validator, workflow, state and costs | Offline pure-logic tests pass; Bedrock access verified |
| 6 | Package and deploy AgentCore Runtime | AWS-hosted MCP smoke test, Claude known-good/bad validation and three-scene workflow pass |
| 7 | Local CLI and review server/UI | Async progress, download, resume, stale approval rejection, targeted correction and approved-only export |
| 8 | Richmond end-to-end pilot | Three human-approved outputs, complete usage report, export compatibility |
| 9 | All AFL teams | Explicit full-run selection; 54 approved outputs or an honest exception report |

Offline standard-library tests cover worklist cardinality, correction cap, state transitions, cost deduplication, unknown usage and approval rules using fake adapters. Run with `python -m unittest discover -s tests` once implemented. SDK-dependent tests run through deployed AWS components and cover missing references, malformed model output, validation-only retry, duplicate claims, persistence interruption, resume, stale approvals and preservation of approved assets. Paid smoke tests are explicit and use one-image scope first. No complete local agent or local MCP setup is required.

**Deferred unless the pilot proves a need:** concurrent generation, a dedicated database, queue, automatic recovery watchdog, additional MCP tools, extra agents, hosted frontend, CI/CD and automated publishing.

**Current status:** Windows Python 3.13 and Boto3 1.45.1 verified, AWS CLI authentication verified, dedicated S3 bucket created with versioning, public access block and SSE-S3, OpenAI secret metadata verified, Claude Sonnet 4.6 inference verified using `us.anthropic.claude-sonnet-4-6`, and Lambda role/policy names verified. Lambda deployed Active/Successful; direct paid image editing smoke test passed with GPT Image 2.6 Sunburst, S3 candidate persistence, download and token usage capture verified. Developer subsequently reported the cross-team transformation appeared to work. Production output dimensions and automated visual validation are outstanding. Runtime and Gateway are deployed; basic Strands and MCP discovery probes passed. Full workflow and UI remain planned.

## First Lambda implementation — current instructions

Use CMD in the existing activated virtual environment:

```cmd
cd /d C:\Dev\afl-agent
git pull
python -m compileall -q tools scripts lambda
python -m scripts.deploy lambda --build-only
```

The build targets Python 3.12 Linux x86_64, irrespective of Windows ARM64 or laptop Python 3.13. It installs dependencies into build/image-editor, not the laptop environment. The generated ZIP is dist/image-editor.zip. If compatible binary wheels are unavailable, stop and inspect the build error rather than installing cloud packages into the laptop environment.

After the build succeeds, deploy:

```cmd
python -m scripts.deploy lambda
```

This checks the AWS account, existing dedicated S3 bucket, role and secret, asks for confirmation, builds and uploads a ZIP and creates or updates the named Lambda. The OpenAI key is never retrieved by the laptop script. The initial model setting is gpt-image-2.6-sunburst, size 1024x1536, medium quality; these are verified pilot settings, not a verified production resolution. No images are generated during deployment.

For the first paid smoke test, provide one original PNG and one or more approved Richmond kit reference PNGs (paths below are examples; create or substitute actual files):

```cmd
python -m scripts.smoke_test image --original scenarios/afl/spectacular-mark/input/scene1-start-masked.png --reference references/afl/richmond/kit.png
```

The client uploads versioned inputs, writes a one-attempt manifest and invokes Lambda directly. On success it downloads the candidate and prints actual dimensions and available usage. A 1024x1536 result is for inspection only, not compatible with the production 1080x1920 requirement. No automatic resize or publication. Do not resubmit a new run on an uncertain outcome until its previous S3 attempt records have been inspected. Model validation, MCP registration and cost aggregation follow later. The current tool contract also includes scenario_id to locate the run safely; Gateway must supply it from the trusted workflow context. The direct Lambda smoke test has passed in AWS; Runtime-to-Gateway discovery has passed; paid MCP tool invocation subsequently passed.

### Verified Lambda milestone — 16 December 2026 (Melbourne)

| Setting | Verified result |
|---|---|
| AWS region | us-east-1 |
| Local environment | Windows CMD, Python 3.13.14, Boto3 1.45.1 |
| S3 | Dedicated account-specific bucket, versioning, public access blocked, SSE-S3 |
| Bedrock reasoning | us.anthropic.claude-sonnet-4-6; Converse test passed |
| Lambda | afl-template-image-editor; Python 3.12, x86_64, 1024 MB, 300 seconds; deployment Active/Successful |
| Execution role | AFLTemplateImageToolRole; managed logging policy and scoped inline policy |
| OpenAI credential | afl-template-agent/openai in Secrets Manager; successful image API authentication |
| Image editing | gpt-image-2.6-sunburst, medium, 1024x1536; direct smoke test successful |
| Output | Versioned PNG candidate and attempt JSON in S3; local download and token usage recorded |

The successful recorded request returned 3,047 input tokens and 1,132 output tokens (4,179 total). A later test using a different original team was reported visually successful by the developer; this is not an automated validation result. The earlier model returned HTTP 400 invalid_value for model, so the deployment default now uses the verified model. HTTP 400/429 diagnostics capture structured provider fields without raw messages or credentials. OpenAI API charges are separate from AWS charges. Team references must be free of AFL/club logos, sponsor and manufacturer branding. The direct smoke test deliberately generates only one image; the full agent pilot will process all three scenes. No production assets were targeted by the smoke test. Next: Gateway IAM and MCP tool registration; final 1080x1920 output compatibility remains open.

## Runtime milestone 1 — connectivity only

Gateway and Lambda MCP target are Ready in the console; Runtime IAM role and inline policy have been created. Runtime-to-Gateway tool discovery passed; actual tool invocation subsequently passed. Build the Runtime ZIP with `python -m scripts.deploy runtime --build-only`. ARM64 Linux Python 3.12 wheels are staged separately from Lambda and the laptop. To build and upload to the dedicated S3 deployment/runtime prefix, run `python -m scripts.deploy runtime`. Create the Runtime in the AWS Console using S3 source, Python 3.12, ARM64, root entry point main.py, role AFLTemplateAgentRuntimeRole, public network mode (IAM authenticated). Set WORKSPACE_REGION=us-east-1, CLAUDE_MODEL_ID=us.anthropic.claude-sonnet-4-6, and GATEWAY_URL to the actual Gateway resource URL. Select runtime name afl_template_agent. Use `python -m scripts.smoke_test runtime --runtime-arn YOUR_RUNTIME_ARN --probe health`, followed by claude and discover probes. Only the Claude probe invokes a model; no image generation is exposed by this milestone. The MCP transport uses fresh SigV4 credentials and initialize/list; actual negotiated version and tool name must be verified. Full workflow, MCP tool calls, visual validation, async tasks and cost tracking remain later milestones. Health, Claude and discovery probes have passed in the deployed AWS Runtime.

### Image editing constraints — masked user only

Historical smoke-test milestone: the Lambda's BASE_PROMPT was the legacy editing instruction. The current configured workflow uses the versioned prompt layers instead.  The first image is the original scene; subsequent images (including kit.png) supply approved team colours and garment design. Identify the user by their solid grey masked head, never by their original jersey colour or position. Change only their jersey and shorts; preserve socks, boots, head mask, body, pose, occlusions, all other players and all scene elements. Do not introduce branding or logos on edited garments. Existing non-target content is preserved. Additional Runtime correction instructions must not override these constraints. Claude validation will check the same rules once implemented. Prompt-based preservation is not a pixel-level guarantee; ambiguous targets and unwanted changes must be rejected during validation/review. The revised prompt was redeployed and a direct Lambda smoke test returned SUCCESS; visual preservation still needs review; no IAM, Gateway or MCP schema changes are needed.

## Verified Runtime connectivity — 16 December 2026

All three service roles are created. Gateway and its image-editor Lambda target are Ready. Runtime afl_template_agent, platform V1, Python 3.12 ARM64, version 1 and default endpoint are deployed. HTTP inbound with IAM authentication; public networking, port 8080, /invocations; no remote access or mounted filesystem. Gateway inbound IAM, outbound service role, MCP 2025-11-25, sessions and streaming disabled. The successful health, Claude and discovery probes verified Runtime startup, Strands inference via the selected Claude inference profile, SigV4 Gateway authentication and the registered tool name image-editor___generate_team_image. The build resolved Strands 1.1.0 and MCP 1.10.1; review dependency versions before broader functionality. The Runtime currently does not let Claude autonomously invoke tools.

### Runtime milestone 2 — single paid MCP invocation

The image smoke-test client now optionally accepts --runtime-arn. It creates a fresh versioned smoke-test manifest and one allowed attempt, asks for payment confirmation, calls the Runtime, which discovers and invokes the fixed MCP tool through Gateway. The Lambda's existing idempotent claim and editing restrictions remain unchanged. S3 result.json is authoritative; transport errors are uncertain and must not trigger automatic retries. This is an explicit connectivity probe, not autonomous Strands tool orchestration. No changes to Lambda, IAM or Gateway are intended.

Build and upload the updated Runtime ZIP with:

```cmd
git pull
python -m compileall -q agent tools scripts
python -m scripts.deploy runtime
```

In the console update the existing afl_template_agent Runtime with the newly uploaded S3 ZIP, retaining its role, environment variables, entry point and Python version. Verify the updated version and DEFAULT endpoint before testing. Use the actual Runtime ARN:

```cmd
python -m scripts.smoke_test image --runtime-arn YOUR_RUNTIME_ARN --original scenarios/afl/spectacular-mark/input/scene1-start-masked.png --reference references/afl/richmond/kit.png
```

This route passed the paid end-to-end test on Runtime version 2 (run dd1222dcbdb44fef88c5e8866b1a0f53; 4,371 total tokens). The direct Lambda route remains available without --runtime-arn. No production-compatible dimensions, full three-scene workflow, visual validator or automatic corrections have been proven.


## Runtime milestone 3 — three-scene Richmond pilot

The new generate_team_set operation invokes the existing Gateway MCP image editor sequentially for scene1, scene2 and scene3, using a single versioned kit reference and one allowed attempt per scene. Stops on unsuccessful or uncertain results; no automatic paid retries. The local launcher uses Boto3 Runtime API, not MCP; Runtime uses MCP. The launcher reads authoritative S3 attempt results, downloads versioned candidates, checks checksums, and reports known token totals separately from missing usage. No Claude validation, autonomous Strands orchestration, dollar estimates or production export yet. The synchronous pilot has a 1,100-second client read timeout; actual AWS service limits and batch execution remain to be verified.

After updating the existing Runtime ZIP and confirming DEFAULT points to the new version, run:

```cmd
python -m scripts.generate_team_set --runtime-arn YOUR_RUNTIME_ARN
```

Historical default inputs: scenarios/pilot/input/scene1-start-masked.png through scene3-start-masked.png (removed locally; for an explicit legacy test use --input-dir scenarios/afl/spectacular-mark/input), references/afl/richmond/kit.png. Explicit confirmation authorises up to three paid image edits. Results download to scenarios/pilot/output/<run-id>/richmond/ with report.json. These are inspection candidates, not production assets. Never repeat an uncertain run blindly.

Future approved-only export will mirror the verified production repository structure: export/scenarios/afl-grand-final-winning-kick/v1/teams/<team>/scene1-start-masked.png (and scene2/scene3). Human approval and verified 1080x1920 compatibility are required before export; manual CMD robocopy preview (/L) and copy into the production checkout are separate from agent generation. No automatic commit or publication. Production repository is unchanged.

## Appendix — deployed IAM policies and trust relationships

The following are the full **inline permissions policies and trust policies**
returned by AWS IAM on 17 December 2026, formatted as JSON. The account-specific
ARNs are intentional; replace them when deploying to another account or region.
ARNs and role names are resource identifiers; no actual access keys, session tokens
or OpenAI API key values are included. The Lambda managed logging policy is
documented separately below. Do not assume this snapshot reflects future IAM changes.

### Runtime role policy and trust

Role: `AFLTemplateAgentRuntimeRole`  
Inline policy: `AFLTemplateAgentRuntimePolicy`

#### Permissions policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeClaude",
      "Effect": "Allow",
      "Action": [
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream"
      ],
      "Resource": [
        "arn:aws:bedrock:us-east-1:134387458447:inference-profile/us.anthropic.claude-sonnet-4-6",
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6"
      ]
    },
    {
      "Sid": "InvokeGateway",
      "Effect": "Allow",
      "Action": "bedrock-agentcore:InvokeGateway",
      "Resource": "arn:aws:bedrock-agentcore:us-east-1:134387458447:gateway/afl-template-gateway-6ieowaxulm"
    },
    {
      "Sid": "ListWorkspace",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::afl-template-agent-134387458447-us-east-1"
    },
    {
      "Sid": "ReadWorkspace",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:GetObjectVersion"
      ],
      "Resource": [
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/references/*",
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*",
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/deployment/runtime/*"
      ]
    },
    {
      "Sid": "WriteWorkflowState",
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*/runs/*"
    },
    {
      "Sid": "ProtectApprovedAssets",
      "Effect": "Deny",
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*/approved/*"
    },
    {
      "Sid": "RuntimeLogGroups",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:DescribeLogStreams",
        "logs:PutResourcePolicy"
      ],
      "Resource": "arn:aws:logs:us-east-1:134387458447:log-group:/aws/bedrock-agentcore/runtimes/*"
    },
    {
      "Sid": "RuntimeLogStreams",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "arn:aws:logs:us-east-1:134387458447:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"
    },
    {
      "Sid": "DescribeLogs",
      "Effect": "Allow",
      "Action": "logs:DescribeLogGroups",
      "Resource": "arn:aws:logs:us-east-1:134387458447:log-group:*"
    },
    {
      "Sid": "RuntimeTracing",
      "Effect": "Allow",
      "Action": [
        "xray:PutTraceSegments",
        "xray:PutTelemetryRecords",
        "xray:GetSamplingRules",
        "xray:GetSamplingTargets"
      ],
      "Resource": "*"
    },
    {
      "Sid": "RuntimeMetrics",
      "Effect": "Allow",
      "Action": "cloudwatch:PutMetricData",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "cloudwatch:namespace": "bedrock-agentcore"
        }
      }
    }
  ]
}
```

#### Trust policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "bedrock-agentcore.amazonaws.com"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "134387458447"
        },
        "ArnLike": {
          "aws:SourceArn": "arn:aws:bedrock-agentcore:us-east-1:134387458447:runtime/afl_template_agent-*"
        }
      }
    }
  ]
}
```

### Gateway role policy and trust

Role: `AFLTemplateAgentGatewayRole`  
Inline policy: `AFLTemplateGatewayInvokePolicy`

#### Permissions policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeImageEditingLambda",
      "Effect": "Allow",
      "Action": "lambda:InvokeFunction",
      "Resource": [
        "arn:aws:lambda:us-east-1:134387458447:function:afl-template-image-editor"
      ]
    }
  ]
}
```

#### Trust policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "bedrock-agentcore.amazonaws.com"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "134387458447"
        },
        "ArnLike": {
          "aws:SourceArn": "arn:aws:bedrock-agentcore:us-east-1:134387458447:gateway/afl-template-gateway-*"
        }
      }
    }
  ]
}
```

### Lambda role policy and trust

Role: `AFLTemplateImageToolRole`  
Inline policy: `AFLTemplateImageToolPolicy`

#### Permissions policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadReferenceImages",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:GetObjectVersion"
      ],
      "Resource": [
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/references/*",
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*/input/*"
      ]
    },
    {
      "Sid": "ReadRunState",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": [
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*/runs/*"
      ]
    },
    {
      "Sid": "WriteGenerationAttempts",
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": [
        "arn:aws:s3:::afl-template-agent-134387458447-us-east-1/scenarios/*/runs/*/items/*/attempts/*"
      ]
    },
    {
      "Sid": "RetrieveOpenAIKey",
      "Effect": "Allow",
      "Action": "secretsmanager:GetSecretValue",
      "Resource": "arn:aws:secretsmanager:us-east-1:134387458447:secret:afl-template-agent/openai-2Jyb6C"
    }
  ]
}
```

#### Trust policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "lambda.amazonaws.com"
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
```

#### Attached AWS managed logging policy

Previously confirmed attachment: `arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole`. The following is AWS's [published managed policy JSON](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AWSLambdaBasicExecutionRole.html) (default v1), not an independently retrieved account-specific policy version.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents"
      ],
      "Resource": "*"
    }
  ]
}
```

### Read-only verification commands (Windows CMD)

Retrieve the current inline policies:

```cmd
aws iam get-role-policy --role-name AFLTemplateAgentRuntimeRole --policy-name AFLTemplateAgentRuntimePolicy --query PolicyDocument --output json
aws iam get-role-policy --role-name AFLTemplateAgentGatewayRole --policy-name AFLTemplateGatewayInvokePolicy --query PolicyDocument --output json
aws iam get-role-policy --role-name AFLTemplateImageToolRole --policy-name AFLTemplateImageToolPolicy --query PolicyDocument --output json
```

Retrieve the current trust policies:

```cmd
aws iam get-role --role-name AFLTemplateAgentRuntimeRole --query Role.AssumeRolePolicyDocument --output json
aws iam get-role --role-name AFLTemplateAgentGatewayRole --query Role.AssumeRolePolicyDocument --output json
aws iam get-role --role-name AFLTemplateImageToolRole --query Role.AssumeRolePolicyDocument --output json
```

Check all managed policy attachments and inline policy names, including any changes
since this snapshot:

```cmd
for %R in (AFLTemplateAgentRuntimeRole AFLTemplateAgentGatewayRole AFLTemplateImageToolRole) do aws iam list-attached-role-policies --role-name %R
for %R in (AFLTemplateAgentRuntimeRole AFLTemplateAgentGatewayRole AFLTemplateImageToolRole) do aws iam list-role-policies --role-name %R
```

IAM references: [AgentCore Runtime permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html), [AgentCore Gateway permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-prerequisites-permissions.html), [Lambda execution role](https://docs.aws.amazon.com/lambda/latest/dg/lambda-intro-execution-role.html).
