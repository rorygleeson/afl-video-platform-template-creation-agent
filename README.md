# Sports Reference Image Creation Agent

A cloud-hosted workflow for generating **team-specific reference images for sports video scenarios**. Originally built for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform), it is a standalone content creation tool, not the video-generation application itself.

The same workflow supports configurable sports, scenarios, teams and scenes. AFL Spectacular Mark is the live implementation; cricket is an example configuration tested with offline adapters, not yet proven in AWS. New sports that require different kinds of edits or correction rules may require extending the code and testing the new scope.

## 1. Architecture at a glance

```text
YOUR WINDOWS LAPTOP                    AWS CLOUD
-------------------                    ---------
Python CLI + AWS credentials
       |
       | AWS API (Boto3, IAM/SigV4)
       v
       +-----------------------------> AgentCore Runtime (Python workflow)
                                             |
                                             | AWS SDK + Runtime IAM role
                                             +----> S3: master images, kits, config,
                                             |      manifests and review records
                                             |
                                             +----> Amazon Bedrock: Claude visual review
                                             |
                                             | MCP over HTTPS, IAM/SigV4
                                             v
                                       AgentCore Gateway (one MCP tool)
                                             |
                                             | Gateway role: lambda:InvokeFunction
                                             v
                                       Image editor Lambda
                                             |
                                             +----> S3: read originals/kits, write candidates
                                             +----> Secrets Manager: OpenAI API key
                                             +----> OpenAI Images API: edit image

Laptop <------------------------------ S3: poll progress, download candidate PNGs
                                           and report.json using Boto3
```

### What runs where?

| Component | What it actually does |
|---|---|
| **Laptop / local CLI** | Edit source and configuration, upload master images when needed, package deployments, submit the selection to AWS, confirm the paid job, poll S3 and download the results. Never runs the image-generation or visual-review workflow. |
| **AgentCore Runtime** | Runs the Python orchestration code in AWS. Loads configuration from S3, discovers teams, pins assets, creates the batch, controls the sequence, invokes the MCP tool, calls Claude directly and decides whether bounded corrections are needed. |
| **AgentCore Gateway** | Managed MCP endpoint. Exposes and routes the image-editing tool to Lambda. No image editing, visual review or S3 reads occur here. |
| **Lambda** | The implementation of the image editing tool. Checks the authorized attempt and source versions, retrieves the OpenAI key, calls OpenAI and saves the candidate and metadata in S3. |
| **Amazon Bedrock / Claude** | Vision-capable model. Compares original, kit and candidate and returns a structured visual verdict. |
| **OpenAI Images API** | Generates the edited image using original scene + target team's kit reference + editing instructions. Billed separately from AWS. |
| **Amazon S3** | Durable private workspace: versioned master images, reusable kits, configuration, run state, candidates, validation records and deployment ZIPs. |
| **CloudWatch** | Runtime and Lambda diagnostic logs. |

### What is the local CLI (previously called the launcher)?

It is simply the Python command run in CMD on the laptop:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team carlton --runtime-arn YOUR_RUNTIME_ARN
```

The local CLI is **not** another agent, server or AWS service. The script uses Boto3 to invoke AgentCore Runtime's AWS API; it is not an MCP client. Runtime prepares the worklist from S3. The script displays the proposed scope, asks for confirmation, sends the start request and then polls S3. It can download completed candidate files even though it does not generate them. Closing the local polling window does not cancel a running cloud batch.

### Do we really use MCP?

**Yes. One MCP tool is currently registered, backed by one Lambda function.** MCP is the tool discovery and invocation protocol; Lambda is where the tool code executes.

- Runtime signs HTTPS JSON-RPC requests to Gateway using IAM/SigV4 and initializes the MCP connection, lists tools and calls the allowlisted tool.
- Gateway exposes `image-editor___generate_team_image`.
- Gateway invokes `afl-template-image-editor` with its own AWS service role.
- The tool takes scenario_id, run_id, team_id, scene_id and attempt_id; editing_instructions is optional for historical operations and rejected if nonempty for configured runs.
- Lambda returns small JSON metadata, not image bytes. The candidate is stored in S3.
- The MCP version observed in live discovery is 2025-11-25. The client is implemented in `tools/gateway_client.py`.
- S3 and Claude are **not** MCP tools in this design. Runtime uses normal Boto3 APIs for both. A custom MCP server on the laptop, or an MCP wrapper around S3, is unnecessary.

The batch controller is deterministic Python, not an autonomous LLM selecting arbitrary tools. Claude is responsible for visual reasoning. The Strands SDK is present in Runtime and used by the Claude connectivity probe; the configured generation/review pipeline uses Python, the signed MCP client and Bedrock Converse directly.

### How does Runtime access S3 and authenticate?

S3 is not mounted as a local drive. Runtime uses Boto3 S3 API calls with temporary credentials supplied by its execution role: ListBucket to discover kits, GetObject/GetObjectVersion for config and images, PutObject for run records. S3 version IDs and SHA-256 hashes identify exact inputs; the candidate and its review are saved under the run's attempt path.

| Connection | Authentication and authorization |
|---|---|
| Laptop → Runtime and S3 | Existing AWS CLI profile / Boto3 credential chain, IAM user `NewLaptop` in this development account, SigV4-signed AWS API requests. The caller's permissions determine which APIs and resources it can access. |
| Runtime → S3 and Bedrock | `AFLTemplateAgentRuntimeRole` temporary AWS credentials, SDK/SigV4; scoped S3 and Bedrock inference permissions. |
| Runtime → Gateway | Same Runtime role; SigV4 IAM inbound authentication and permission to invoke the specific Gateway. |
| Gateway → Lambda | `AFLTemplateAgentGatewayRole`; Gateway assumes this role to invoke the allowlisted Lambda. |
| Lambda → S3 and Secrets Manager | `AFLTemplateImageToolRole` temporary credentials; authorized image reads, attempt writes and retrieval of one secret. |
| Lambda → OpenAI | OpenAI API key retrieved at execution time from Secrets Manager, HTTPS API call. Not AWS IAM, and not a Bedrock model call. |

A **trust policy** identifies which service may assume a role. A **permissions policy** identifies which actions/resources that role may use. The managed AgentCore service assumes the role to run Runtime or Gateway on our behalf; this does not give every caller permission to invoke them. Inbound caller authorization is separate. No laptop AWS access key or OpenAI API key is passed in a Runtime/MCP payload.

[Full IAM overview and deployed trust/permissions policies](#iam-roles-and-permissions--deployed-aws-configuration).

## 2. What the agent produces

Provide one original master PNG per scene and a reusable kit PNG per team in a sport. The original scene establishes action, composition and target identity; the kit image specifies the desired uniform. Output is a candidate reference PNG for each selected team × scene, plus a report. The output is intended to feed the separate sports video pipeline after manual approval and resolution checks. This project does not generate videos, insert a customer's selfie, stitch video or publish production assets.

Examples:

| Sport | Scenario | Scenes | Teams | Reference image output |
|---|---|---:|---:|---:|
| AFL | spectacular-mark | 3 | 18 | 54 |
| Cricket | ashes-winning-six (example) | 4 | Configured by uploaded kits | 4 × selected teams |
| Any new compatible sport | Any new configured scenario | Up to 4 selected per batch | Configured by uploaded kits | Selected teams × selected scenes |

The configured code is sport/scenario-driven, not tied to a hardcoded AFL team list, three scenes, or one scenario. Existing limits apply: up to four selected scenes per batch, max 60 initial edits, one kit.png per team, versioned PNGs, and controlled garment/preservation correction recipes. More scenes or larger team sets require separate scoped batches. Complex sports/equipment changes outside the existing permitted garment/correction scope require code review and live testing before use. SOCK_DESIGN is currently authorized only for AFL prompt version 2 or later.

### Current status — 17 December 2026

| Capability | Evidence / status |
|---|---|
| Windows CLI, S3, IAM, Lambda, Gateway MCP and Runtime | Deployed and exercised in AWS |
| Config-driven background generation, monitoring and downloads | Live single-team batches completed |
| Claude structured visual review | Live; contradictory PASS response fixed and Richmond Scene 1 recheck passed in one call |
| Richmond pilot | Three individual Claude passes across original review and diagnostic recheck; original batch remains INCOMPLETE |
| Carlton end-to-end | Batch fa6d6e37cab94286ba0a3b0ec2bb44af reported SUCCESS with all three scenes downloaded |
| Updated Spectacular Mark masters | Scene 1 football removed, new PNG uploaded; all 18 kits and 3 master versions verified by read-only preflight |
| Full 18-team run | Not launched yet |
| Additional sport | Cricket example covered by offline tests; no live cricket generation yet |
| Automated human approval/export, production resize and publishing | Not implemented; human review is required |

The old Richmond and Carlton candidates were generated before the Scene 1 master update. The new full batch should include both teams again. The current Scene 1 master has S3 VersionId `pT6Q.QC5Rn2TonOhoIZYQNKB3bDkHwmT`; old runs retain their pinned versions.

## 3. User Story

Once AWS is set up:

1. I place the original scene PNGs into the sport/scenario input folder and maintain the sport's reusable team kit folders.
2. I add or update the scenario configuration if needed, then upload the input assets and config to S3.
3. I run the local CLI with sport, scenario and team selection and preview the scope with --plan.
4. I authorize the paid batch. The Runtime generates every selected scene for the first team, verifies each with Claude, corrects definite eligible failures and moves to the next team only if all pass.
5. I see live terminal progress while the workflow runs in AWS. I can reattach to an existing batch without generating again.
6. I inspect the downloaded team folders and report, check composition, uniforms and resolution and make the human approval decision. Nothing is published automatically.

![Illustrative local progress interface](docs/user-story-progress.svg)

*Historical mock-up of the intended user experience. The implemented progress display is CMD text showing team/scene/attempt status; dollar estimates and a graphical review UI are not implemented.*

![Illustrative local image review interface](docs/user-story-review.svg)

*Proposed future side-by-side review UI, not a deployed or implemented application. Currently review the downloaded PNGs and report.json manually.*

## 4. Working with multiple sports and scenarios

### Local directories and files

```text
C:\Dev\afl-agent\
  config/
    prompts/global.json
    prompts/afl.json
    prompts/cricket.json
    scenarios/afl/spectacular-mark.json
    scenarios/cricket/ashes-winning-six.json
  references/
    afl/adelaide/kit.png
    afl/carlton/kit.png
    afl/richmond/kit.png
    afl/.../kit.png
    cricket/<team>/kit.png
  scenarios/
    afl/spectacular-mark/
      input/scene1-start-masked.png
      input/scene2-start-masked.png
      input/scene3-start-masked.png
      output/<batch-id>/<team>/<scene-filename>.png
      output/<batch-id>/report.json
    cricket/ashes-winning-six/input/scene1.png
```

Configuration JSON is source-controlled; references, master images, downloaded outputs, build/dist and credentials are Git-ignored. In normal operation S3 is the authoritative source for Runtime. The local CLI does not re-upload masters on every run.

### Adding a sport, scenario or team

No central registry needs editing. Use lowercase IDs (letters, digits, hyphens or underscores; no double hyphen, and combined sport--scenario ID at most 80 characters).

| Change | Required work |
|---|---|
| Add a team | Upload references/<sport>/<team>/kit.png. No config or deployment change. |
| Add a scenario to an existing sport | Add config/scenarios/<sport>/<scenario>.json; prepare its input PNGs and upload both. Reuse sport kits. |
| Add a new sport | Add config/prompts/<sport>.json, one or more scenario JSONs, team kits and master scene PNGs. Check permitted garment/correction scope, IAM access and conduct a single-team live test. |
| Add a scene | Add unique scene ID and PNG filename to the scenario JSON; upload that image. Optional per-scene instructions. |
| Change a master | Replace the canonical S3 object (new version). Existing runs retain the original version. |
| Change a prompt | Edit the relevant JSON layer, increment its version, sync configuration to S3. No redeployment for configuration-only changes within supported capabilities. |

### Prompt hierarchy

| Layer | Scope |
|---|---|
| config/prompts/global.json | General edit restrictions and visual preservation |
| config/prompts/<sport>.json | Sport's target and garment rules |
| config/scenarios/<sport>/<scenario>.json | Scenario-wide instructions and ordered scene list |
| Optional scene.prompt within scenario JSON | Scene-specific generation and verification instructions |

Every prompt layer has version, generation and validation fields. Instructions are concatenated, preserving global constraints. Runtime reads the selected configuration from S3 and saves exact version pointers and prompt-layer hashes in the child manifest. Lambda checks the pinned prompt checksum and does not accept arbitrary caller-provided edits.

Example new AFL scenario file: config/scenarios/afl/training-mark.json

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
      "generation": "Preserve the player's raised arms and visible football.",
      "validation": "Check raised arms and football position."
    }}
  ]
}
```

For a different sport, use the checked-in cricket example as a starting point and specify the intended target and allowed garment changes. Do not assume the AFL rules apply. The generic workflow uses a fixed correction allowlist; extend it only with trusted code if the new sport requires other corrections. All PNG filenames in the JSON must match the files uploaded to S3.

For Spectacular Mark, the desired action continuity is: Scene 1 no ball visible, Scene 2 ball descending toward the leap, Scene 3 ball held by the masked player. The current master images establish this state. The existing scene-preservation instructions prohibit introducing or moving objects; manually check that Scene 1 remains ball-free.

## 5. Storage and uploading inputs

The deployed bucket is private, versioned, SSE-S3 encrypted, with public access blocked: `afl-template-agent-134387458447-us-east-1`. Replace the account/region for a different deployment.

```text
S3 workspace/
  references/<sport>/<team>/kit.png
  scenarios/_config/input/prompts/global.json
  scenarios/_config/input/prompts/<sport>.json
  scenarios/_config/input/scenarios/<sport>/<scenario>.json
  scenarios/<sport>--<scenario>/
    input/master/<scene-filename>.png
    runs/<batch-id>/
      batch.json
      batch-start.json
      progress/<team>-started.json
      progress/<team>-result.json
      batch-result.json
    runs/<child-run-id>/
      manifest.json
      items/<team>/<scene>/attempts/<attempt-id>/
        request.json
        candidate.png
        result.json
        validation-request.json
        validation-call-1-request.json
        validation-call-1-result.json
        validation.json
        rechecks/<recheck-id>/validation.json
  deployment/runtime/<sha256>.zip
  deployment/lambda/<sha256>.zip
```

The flat sport--scenario S3 namespace preserves the existing Gateway tool contract. One child run per team, including a single-team batch. Master image bytes and kits are reused without uploading duplicate run copies. The Runtime snapshots S3 version and SHA-256 from the same GET; Lambda verifies version/hash before sending assets to OpenAI. Do not delete old versions. The normal batch path uses PNG bytes, not renamed WebP/JPEG files.

Commands for the current AFL scenario, from the project folder:

```cmd
aws s3 sync references/afl s3://afl-template-agent-134387458447-us-east-1/references/afl/ --region us-east-1
aws s3 sync scenarios/afl/spectacular-mark/input s3://afl-template-agent-134387458447-us-east-1/scenarios/afl--spectacular-mark/input/master/ --region us-east-1
aws s3 sync config/prompts s3://afl-template-agent-134387458447-us-east-1/scenarios/_config/input/prompts/ --region us-east-1
aws s3 sync config/scenarios s3://afl-template-agent-134387458447-us-east-1/scenarios/_config/input/scenarios/ --region us-east-1
```

Replace only one changed master explicitly:

```cmd
aws s3 cp scenarios\afl\spectacular-mark\input\scene1-start-masked.png s3://afl-template-agent-134387458447-us-east-1/scenarios/afl--spectacular-mark/input/master/scene1-start-masked.png --region us-east-1
```

Do not use --delete on these syncs. Do not sync output folders to the master prefix.

## 6. Day-to-day commands (Windows CMD)

From the activated virtual environment, use the deployed Runtime ARN:

```cmd
cd /d C:\Dev\afl-agent
set RUNTIME_ARN=arn:aws:bedrock-agentcore:us-east-1:134387458447:runtime/afl_template_agent-yHdmuh2tQk
```

Plan a single team without paid model calls or writes:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team carlton --runtime-arn %RUNTIME_ARN% --plan
```

Run one team (asks for confirmation before starting generation):

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --team carlton --runtime-arn %RUNTIME_ARN%
```

Plan and then run all 18 teams. The expected team count guard prevents accidental omission/addition. Runtime discovers canonical references/afl/<team>/kit.png objects and ignores nested historical smoke/pilot copies.

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --all-teams --expected-teams 18 --runtime-arn %RUNTIME_ARN% --plan
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --all-teams --expected-teams 18 --runtime-arn %RUNTIME_ARN%
```

Only run the second command when ready to pay for the whole batch. The plan checks versioned inputs and PNG signatures, not actual visual quality or production dimensions. It is read-only. The paid command prepares batch/child manifests, then asks for confirmation; declining leaves an unstarted batch without model calls.

Use repeated --scene flags to select a subset, for example --scene scene1 --scene scene2. Default is all configured scenes (up to four selected scenes and 60 initial edits per batch).

Reattach without generating:

```cmd
python -m scripts.generate_scenario --sport afl --scenario spectacular-mark --batch-id YOUR_BATCH_ID --runtime-arn %RUNTIME_ARN%
```

The --batch-id command polls S3 only; it does not invoke Runtime or restart a failed job. Keep the original batch ID if local polling stops or its outcome is uncertain. No automatic resume or blind paid retry is implemented. An unfinished batch must be reconciled against saved S3 records before selecting any new work.

## 7. Generation, Claude review and correction

For each team, the Runtime:

1. Loads the version-pinned manifest and checks Lambda compatibility (no-image config-probe, schema/review policy v2).
2. Invokes Gateway MCP once per selected scene to produce initial candidates. Lambda claims the attempt via conditional S3 writes before making the paid OpenAI call.
3. Reviews all initial candidates for the team. Claude receives the original, approved kit and generated image through Bedrock Converse. Runtime verifies PNG and checksum first.
4. For definite eligible FAILs only, generates a corrected candidate from the **original**, not from the prior edited image. Passing candidates are not regenerated. Claude's free text is saved for audit; only approved correction codes are used to assemble trusted instructions in Lambda. Corrections cannot override original prompt constraints.
5. Reviews corrected candidates and progresses to the next team only if all selected scenes have passed. An uncertain generation, unresolved NEEDS_REVIEW, exhausted FAIL or technical failure stops the remaining batch.

### Review result

Claude's structured output has mutually exclusive shapes:

| Verdict | Model answer | Action |
|---|---|---|
| PASS | Verdict only | Save for manual approval |
| FAIL | Material issues, correction codes and instructions | Correct if eligible and attempt allowance remains |
| NEEDS_REVIEW | Material uncertainty issues, no correction fields | Stop automated work; investigate manually |

The Python validator rejects malformed or contradictory data and normalizes the valid response into the saved review format. One explicit malformed/truncated response can trigger one Claude-only retry with the diagnostic reason; a valid NEEDS_REVIEW or uncertain provider/transport failure does not get retried. Candidate claims and review claims prevent duplicate automatic requests; they cannot guarantee exactly-once external billing after an uncertain failure.

AFL review checks the grey-masked user's guernsey, shorts **and socks**, and preserves boots, mask, skin, pose, every other player, scene framing, ball presence/absence and other existing objects. Do not introduce branding or text on edited garments. Perspective and occlusion matter; hidden/tiny details are not grounds for material FAIL alone. Claude is an AI visual judge, not pixel-perfect proof.

### Limits and usage

| Scope | Initial OpenAI edits | Max edits (3 per scene total) | Max Claude calls (2 per candidate) |
|---|---:|---:|---:|
| One 3-scene team | 3 | 9 | 18 |
| 18 teams × 3 scenes | 54 | 162 | 324 |
| Maximum 60 initial edits | 60 | 180 | 360 |

These are ceilings, not expected consumption or a monetary budget. OpenAI image-edit usage and Bedrock usage are tracked separately; no USD estimates yet. Unknown usage is not assumed zero. Other AWS charges are separate.

Runtime uses a sequential background worker and native async task tracking. Its default work deadline is 7h45m (configurable lower via BATCH_WORK_SECONDS), leaving margin within the configured session limit. Confirm your deployment's session lifecycle settings. Deadline or uncertain outcomes stop new work; no guarantee that a full batch completes in one session. No concurrency, watchdog, queue or separate orchestration service.

### Logging, diagnostics and output review

Runtime emits JSON events to CloudWatch with batch, team, scene, attempt, status, duration and known token usage. S3 contains authoritative request/result/validation records and immutable candidate versions. The laptop polls S3 for progress and downloads the latest available successful generation candidate per scene and a report with attempt history. Diagnostic rejected model text is bounded and kept in private S3, not printed to CloudWatch. Credentials and raw provider exception bodies are not logged.

A Claude-only recheck is available for an existing inconclusive candidate:
```cmd
python -m scripts.reverify_scene --sport afl --scenario spectacular-mark --team richmond --scene scene1 --run-id 595ccbca94994d369daf08fb2e75b004 --attempt attempt-1 --runtime-arn %RUNTIME_ARN%
```

Use the child run ID, not the batch ID. Only an existing NEEDS_REVIEW of the same version is eligible; batch-associated runs must be terminal. Confirmation authorizes up to two Claude calls, zero new OpenAI edits. A separate S3 recheck record never changes the original verdict, triggers correction, or grants production approval. Do not reuse it to rerun already-passing candidates.

The local report is SUCCESS only when the Runtime reports SUCCESS and all candidates download and have valid PASS reviews; partial results are explicitly INCOMPLETE. Open the output folder and inspect every PNG. The verified OpenAI default returns **1024 × 1536 (2:3)**, whereas the AFL Video Platform requires **1080 × 1920 (9:16)**. Master resolution alone does not fix this difference. Do not stretch or silently crop candidates for production. A separate aspect-preserving conversion or suitable model output, visual QC and approved-only export must be implemented/tested before publishing. No automatic publishing, human approval UI or approved-only export exists today.

## 8. Initial setup and deployment

These steps are for a new installation or actual code changes, not routine image generation.

### Windows laptop

Install Git, Python 3.13 and AWS CLI v2. No local Strands installation, Docker, Node.js, OpenAI SDK, MCP server or dedicated AgentCore CLI required.

```cmd
cd /d C:\Dev
git clone https://github.com/rorygleeson/afl-video-platform-template-creation-agent.git afl-agent
cd afl-agent
py -3.13 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
aws configure list-profiles
aws sts get-caller-identity
aws configure get region
```

For an existing installation, activate .venv and git pull. The laptop uses the existing configured AWS credentials; prefer temporary scoped credentials for ongoing use. Never commit credentials or secrets. If using a named profile set AWS_PROFILE appropriately. Root requirements.txt is Boto3 only. Cloud packages are downloaded into separate Linux build directories, not installed into the laptop virtual environment.

### AWS setup

1. In us-east-1, create the private, versioned workspace bucket with encryption and public-access block.
2. Create or reuse an authorized OpenAI API project with billing, API key and image editing access. Store JSON key OPENAI_API_KEY in Secrets Manager secret afl-template-agent/openai. Never put the actual key in Git or CLI arguments. OpenAI API usage is billed separately; a ChatGPT subscription is not API credit.
3. Create the three service roles using the IAM overview and full appendix below. Check laptop identity access separately. Verify AWS STS account and Bedrock model access.
4. Deploy Lambda, then create Gateway and MCP target, then deploy Runtime. Use the following verified development resource settings.

| Component | Settings |
|---|---|
| Lambda | afl-template-image-editor; Python 3.12, Linux x86_64, handler.handler, 1024 MB, 300s; role AFLTemplateImageToolRole |
| Lambda env | WORKSPACE_BUCKET, OPENAI_SECRET_ID, IMAGE_MODEL=gpt-image-2.6-sunburst, IMAGE_SIZE=1024x1536, IMAGE_QUALITY=medium (deployment script populates these) |
| Gateway | afl-template-gateway; inbound IAM; Amazon Bedrock AgentCore Gateway service role AFLTemplateAgentGatewayRole |
| Gateway target | MCP target, Lambda ARN, target name image-editor, aggregated (not passthrough), outbound IAM role; no separate self-hosted MCP server |
| Gateway protocol | MCP 2025-11-25; sessions and response streaming disabled in verified deployment |
| Runtime | afl_template_agent; S3 ZIP source, Python 3.12, Linux ARM64, main.py entry point, role AFLTemplateAgentRuntimeRole; HTTP, IAM inbound auth; public networking (not public unauthenticated access), port 8080 |
| Runtime env | WORKSPACE_REGION=us-east-1; GATEWAY_URL=actual Gateway endpoint URL; CLAUDE_MODEL_ID=us.anthropic.claude-sonnet-4-6 |
| Endpoint | DEFAULT for development; update existing Runtime, verify READY and endpoint version |

The cloud names retain the original AFL prefix for compatibility. New sports use the same components.

### Deploy Lambda

```cmd
python -m scripts.deploy lambda --build-only
python -m scripts.deploy lambda
```

The first command only builds dist/image-editor.zip; the second builds, checks account/role/secret/bucket and requests confirmation before uploading and creating/updating Lambda. Python 3.12 Linux x86_64 wheels are staged in build/image-editor. No images generated by these commands.

### Create Gateway target

In AWS Console select the Lambda ARN, use inline tool schema and outbound IAM role. The discovered tool contract is:

```json
[
  {
    "name": "generate_team_image",
    "description": "Generate one authorised candidate image for a scene and team",
    "inputSchema": {
      "type": "object",
      "properties": {
        "scenario_id": {"type": "string", "description": "Scenario storage identifier"},
        "run_id": {"type": "string", "description": "Generation run identifier"},
        "team_id": {"type": "string", "description": "Target team identifier"},
        "scene_id": {"type": "string", "description": "Scene identifier"},
        "attempt_id": {"type": "string", "description": "Authorised attempt identifier"},
        "editing_instructions": {"type": "string", "description": "Additional instructions for legacy runs only"}
      },
      "required": ["scenario_id", "run_id", "team_id", "scene_id", "attempt_id"]
    }
  }
]
```

Use Gateway's inline schema editor; retain the existing target name so the discovered tool name matches the allowlist. Verify discovery rather than assuming registration worked.

### Deploy Runtime

```cmd
python -m scripts.deploy runtime --build-only
python -m scripts.deploy runtime
```

Builds dist/runtime.zip with Linux ARM64 Python 3.12 dependencies and a generated main.py at ZIP root. Second command uploads ZIP to S3 after confirmation only; it does not create/update the Runtime. In the AWS Console create or update the existing Runtime using the printed URI, retaining role, environment, entry point, auth and architecture. Wait for READY and verify DEFAULT endpoint points to the desired version.

### Verify connectivity and regression tests

```cmd
python -m unittest discover -s tests
python -m compileall -q agent tools scripts lambda
python -m scripts.smoke_test runtime --runtime-arn %RUNTIME_ARN% --probe health
python -m scripts.smoke_test runtime --runtime-arn %RUNTIME_ARN% --probe discover
python -m scripts.smoke_test runtime --runtime-arn %RUNTIME_ARN% --probe claude
```

46 offline tests passed after the response-schema fix. Only the Claude probe makes a paid model call. Direct Lambda and MCP one-image smoke tests remain available for developer diagnostics; normal operations use scripts.generate_scenario. Legacy scripts.generate_team_set and scripts.validate_pilot are not the normal workflow.

| Change | Deployment needed |
|---|---|
| README only | None |
| Master image or kit | S3 upload only |
| Prompt/scenario JSON | S3 sync only |
| Runtime reviewer/orchestration code | Rebuild/upload and update Runtime |
| Lambda editor/handler/dependencies | Redeploy Lambda |
| Shared correction contract change | Coordinated Runtime/Lambda deployment + regression tests |
| MCP tool schema or target changes | Update Gateway and verify discovery |

## 9. Code inventory — what the programs actually do

| Path | Responsibility and execution |
|---|---|
| scripts/generate_scenario.py | Laptop CLI, argument checking, calls AWS Runtime API |
| scripts/batch_client.py | Laptop scope confirmation, S3 polling and candidate/report download |
| scripts/review_results.py | Laptop S3 report/status assembly, known usage totals |
| scripts/reverify_scene.py | Laptop command for diagnostic Claude-only invocation |
| scripts/deploy.py, scripts/runtime_deploy.py | Laptop packaging and Lambda deployment / Runtime ZIP upload |
| scripts/smoke_test.py, scripts/runtime_smoke.py | Laptop AWS connectivity and explicit paid smoke clients |
| scripts/generate_team_set.py, scripts/validate_pilot.py | Historical pilot clients |
| agent/runtime.py | Cloud entry point, batch lifecycle, team generation and review orchestration |
| agent/batch.py | Cloud worklist, manifests and sequential background execution |
| agent/preparation.py | Cloud S3-backed configuration, input pinning and single-team preparation |
| agent/validator.py | Claude vision via Bedrock Converse, schema validation, usage, recheck diagnostics |
| agent/events.py | Cloud structured event logging |
| agent/strands_agent.py | Strands Claude connectivity probe inside Runtime |
| tools/gateway_client.py | Cloud Runtime's signed MCP discovery and invocation client |
| tools/scenario_config.py | Shared configuration validation, prompt snapshots, authorized correction recipes and limits |
| tools/master_assets.py | Runtime versioned master reads and checksums |
| tools/s3_storage.py | Shared S3 object reads, writes and conditional claims |
| tools/openai_editor.py | Lambda OpenAI Images API adapter |
| lambda/image_editor/handler.py | Lambda entry point, attempt authorization, editor call, result persistence |
| config/ | Nonsecret sport/scenario/prompt JSON, synced separately to S3 |
| tests/ | Offline unittest suite with fake external adapters; real model calls not required |

All edited source resides in one Git repository. Deployment ZIPs contain only their needed modules and target Linux dependencies; no local .venv, reference images, credentials or Git metadata. Runtime and Lambda use S3 as the durable shared state store, not a shared Python filesystem.

## 10. Release checklist and remaining work

- [x] Local prerequisites and AWS CLI authentication.
- [x] S3 masters, all 18 AFL kits, config and versioning.
- [x] Direct Lambda OpenAI test, MCP discovery and tool invocation through Runtime.
- [x] Background batch progress, download and Claude verification in AWS.
- [x] Bounded correction and response-format retry logic, offline safeguards.
- [x] Carlton single-team success; Richmond diagnostic PASS.
- [x] New Scene 1 master uploaded; all-team read-only preflight succeeds.
- [ ] Execute 18-team batch and review all candidates, including ball-free Scene 1.
- [ ] Verify live non-AFL sport with its own inputs and correction scope.
- [ ] Resolve 9:16 production output size without unintended cropping/stretching.
- [ ] Implement candidate-specific human approval, approved-only export and production integration; no automatic publication.
- [ ] Review IAM write isolation, cost estimates and failure recovery before production.

Historical pilot instructions remain available in Git history; do not recreate pilot or smoke-test local folders for routine work. The old visual workflow illustration is a conceptual sketch, superseded by the actual architecture and sequence above.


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
correction-workflow test. Live Runtime, Gateway and Lambda tests subsequently succeeded. These role definitions are a dated snapshot, not a production access certification.

**Security follow-up:** the current Lambda attempt-write resource wildcard also
matches validation records, and Runtime's run-write permission also matches candidate
records. Application code separates these responsibilities and uses conditional
writes, but the IAM policies do not enforce that separation. Before production,
narrow each role's write scope to its owned record types; review all attached
policies, boundaries, SCPs and resource policies as appropriate. These are a snapshot,
not a new provisioning script or a complete effective-access audit.

[Full deployed IAM policy and trust JSON (appendix)](#appendix--deployed-iam-policies-and-trust-relationships).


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
