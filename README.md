# AFL Video Platform — Template Creation Agent

An AI agent designed to automate the creation of team-specific reference image templates for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform).

## Purpose

For each new video scenario, three default reference images are supplied. The agent creates a version of each image for every AFL team, adapting the player's guernsey, shorts and other visible uniform details to match approved team colours and kit references. The original pose, composition, background, camera angle, lighting and head mask should remain unchanged.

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
python run.py --sport afl --scenario spectacular-mark --input scenarios/spectacular-mark/input
```

This is the proposed CLI interface, not an implemented command yet. The local launcher will upload the three inputs to the dedicated S3 workspace and invoke the deployed AgentCore Runtime using my configured AWS credentials.

### 3. Confirm the generation scope

Before generation, the launcher presents the selected teams, number of scenes, target image count and maximum attempts (default: three total attempts per image). I confirm the scope; no spending limit or budget approval is required. For a complete AFL scenario, the target is 18 teams × 3 scenes = 54 images. During initial testing I can select just one team.

### 4. Let the agent create and review the images

The agent retrieves each team's approved kit references, asks OpenAI to edit the default scene, and uses Claude to inspect the result. If Claude identifies a problem, the agent requests a correction and reviews the new candidate within the agreed limits. I do not need to write individual prompts or manually supervise each generation.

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
| 3. Generate candidate | OpenAI image tool | Edit the default scene using the selected team's reference artwork and instructions. Only the intended uniform details should change. |
| 4. Review candidate | Claude | Compare the original scene, approved team reference and generated image. Assess kit accuracy, composition preservation and unwanted artefacts. Return a structured verdict, issues and correction instructions. |
| 5. Correct or accept | Agent | If the candidate passes, save it for human approval. Otherwise use the review findings to request a corrected edit, provided the attempt limit permits it. Recheck every corrected candidate. |
| 6. Handle exceptions | Agent | If the attempt limit is reached, references are insufficient, or a request outcome is uncertain, stop the affected work and record it as needing review. Never blindly repeat an uncertain paid request. Cost tracking does not stop generation. |
| 7. Report results | Agent | Save candidates and review findings, including team, scene, attempt count, verdict and estimated or recorded cost. Identify missing or unresolved images and report running and final estimated OpenAI and Claude costs separately and combined in USD; other AWS infrastructure charges are excluded unless explicitly measured. |
| 8. Final approval | User | Inspect the candidates and flagged items, approve or reject individual images, and request targeted corrections when needed. Only explicitly approved assets are eligible for subsequent publication to the AFL Video Platform. |

## Visual review criteria

Claude receives the original default image, the relevant approved team reference and the generated candidate. The review checks:

- **Team identity:** guernsey colours, pattern, shorts and visible socks match the approved kit.
- **Scene integrity:** pose, framing, background, lighting, ball, goalposts and other existing elements are preserved.
- **Head mask:** the original mask and surrounding features remain intact where applicable.
- **Image quality:** no unwanted logos, text, extra objects or obvious anatomical and visual artefacts.

The agent records a verdict of `PASS`, `FAIL` or `NEEDS_REVIEW` with concise findings. A model PASS means ready for human review, not published or human-approved. Visual assessment is AI-based rather than pixel-difference validation; only basic file format and dimension checks are performed by code. The review capability must be tested against approved and known-bad examples before scaling.

## Planned technology

Python, Strands Agents, AWS Bedrock AgentCore Runtime and Gateway (MCP), Claude via Amazon Bedrock, OpenAI Image API and Amazon S3. Development and deployment will initially be manual, using local tools, the standard AWS CLI and AWS Console. No CI/CD pipeline, custom web frontend, database or multiple agents are required for the initial version.

This is a standalone internal content creation tool, separate from the existing AFL Video Platform. Team definitions are reusable across scenarios, and the design is intended to support additional sports in the future.

**First milestone:** one team, three scenes, with automated visual review and a bounded correction loop. Full AFL generation requires explicit approval after this test.

**Status:** Initial project planning; implementation has not yet started.

## Implementation and setup guide

This README is the single source of truth for requirements, setup, architecture, implementation, testing and operation. The embedded SVG assets are supporting workflow and user-interface illustrations. Commands marked **planned** are interfaces to implement, not existing scripts.

### 1. Local Windows setup — do this first

Install [Python 3.12](https://www.python.org/downloads/), [Git](https://git-scm.com/download/win) and [AWS CLI v2](https://aws.amazon.com/cli/) if not already installed. VS Code is optional. No Node.js, CI/CD or dedicated AgentCore CLI is required.

Open PowerShell:

```powershell
py -0p
git --version
aws --version
git clone https://github.com/rorygleeson/afl-video-platform-template-creation-agent.git
cd afl-video-platform-template-creation-agent
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install strands-agents bedrock-agentcore boto3 openai pillow pydantic mcp httpx pytest
aws configure list-profiles
aws sts get-caller-identity
```

If already cloned, use the existing folder and run `git pull` instead. Use an existing authorised AWS profile; for an IAM Identity Center profile run `aws sso login --profile PROFILE` first. Set `$env:AWS_PROFILE = "PROFILE"` if needed. Activation of the virtual environment is optional when using the full Python path. Once implemented, use pinned requirements rather than the provisional package list above.

**Verify:** Python and imports work; STS returns the intended AWS account and identity. Do not share credentials or commit keys, .env files, generated images or private references to this public repository.

### 2. AWS foundations

Proposed region: Sydney (ap-southeast-2). Verify AgentCore Runtime, Gateway and the selected image-capable Claude model/inference profile are available to the account and region before provisioning. Use the AWS Console or standard AWS CLI/Boto3.

| Resource | Proposed name / purpose |
|---|---|
| S3 | afl-template-agent-ACCOUNT-ID (dedicated workspace; globally unique name) |
| Secrets Manager | afl-template-agent/openai (OpenAI API key) |
| Runtime role | AFLTemplateAgentRuntimeRole |
| Gateway role | AFLTemplateAgentGatewayRole |
| Lambda role | AFLTemplateImageToolRole |
| Lambda | afl-template-image-editor |
| Gateway | afl-template-gateway |
| Runtime | afl_template_agent |

Set region and inspect account:

```powershell
$env:AWS_DEFAULT_REGION = "ap-southeast-2"
$account = aws sts get-caller-identity --query Account --output text
$bucket = "afl-template-agent-$account"
aws bedrock list-foundation-models --by-provider Anthropic --region $env:AWS_DEFAULT_REGION
```

In S3 Console create the dedicated bucket, keep all public access blocked, enable default encryption and versioning. Confirm ownership before reusing an existing bucket. Use prefixes `references/afl/<team>/`, `scenarios/<scenario>/input/`, `scenarios/<scenario>/runs/<run-id>/`, `scenarios/<scenario>/approved/`, and `deployment/`. Do not automatically expire approved assets or master references.

In [OpenAI API keys](https://platform.openai.com/api-keys), create or reuse an API project with billing and image editing access. In Secrets Manager Console create an Other type of secret named above, with JSON key OPENAI_API_KEY. Do not paste the secret into PowerShell history or GitHub. ChatGPT subscriptions do not include API usage.

Create service-specific IAM roles with the documented trust policies and least-privilege resource permissions:
- Laptop identity: scoped input upload, report download, explicit approval writes, Runtime invocation.
- Runtime: Bedrock model/inference-profile invocation, Gateway invocation, scoped workspace S3 read/write, logging.
- Gateway: invoke only the designated Lambda.
- Lambda: read authorised source/reference prefixes, write candidate/attempt records, read only its OpenAI secret, logging. No approved or production asset writes.

Provision roles as each component is implemented; avoid broad administrator permissions for service execution. Confirm model access with a real small inference request, not just model listing. AWS resources and API calls may incur charges.

### 3. Build and test the image editor locally

Prepare three approved default PNGs and reusable kit reference images plus team configuration (team ID, colours, pattern, shorts, reference filenames, specific instructions). Proposed first team: Richmond, because its sash tests reference fidelity. Keep original and approved references immutable.

Build a Python OpenAI editing tool using the default scene and relevant approved kit references. Use a mask where appropriate; preserve original framing, pose, background, ball, goalposts and head mask. Check actual model-supported output sizes and confirm compatibility with the platform's 1080 x 1920 portrait requirement without stretching or cropping away scene content. Do not claim exact resolution or model compatibility until tested.

Planned command: `python scripts/test_openai.py --team richmond --scene scene1`.

**Exit:** one visually satisfactory candidate saved locally; technical size/format checks pass.

### 4. Build and test Claude visual validation

Use an image-capable Claude model via Amazon Bedrock (Converse or the Strands Bedrock model interface). Supply original, approved kit reference(s) and candidate, clearly identifying their roles. Return schema-validated JSON with verdict PASS/FAIL/NEEDS_REVIEW, issues and correction instructions. Python checks response structure, dimensions and format; visual judgment remains Claude's responsibility, not pixel-difference comparison.

Planned command: `python scripts/test_claude.py --team richmond --scene scene1`.

Test approved examples and known-bad examples (wrong sash, wrong shorts, altered mask, extra ball, changed background and ambiguous kit). Record expected and actual verdicts; improve instructions before scaling. PASS is not human approval.

### 5. Implement the Strands agent locally

One Python/Strands agent prepares editing instructions, invokes the image tool, visually reviews the result and decides how to correct it. Python manages the finite team x scene worklist, attempt limit, progress, checkpointing and approved asset protection. Default maximum is three total generation attempts per image; validation retries do not require generating a new image. Missing references or unresolved visual failures are flagged for human review.

Cost tracking is informational: accumulate OpenAI and Bedrock token/image usage and configured model rates, report running and final USD estimates separately and combined; label missing usage as unknown rather than zero. Exclude other AWS service costs unless measured. No budgets, reservations, spending authorisation or cost-based stopping.

Persist each attempt with a stable ID, outcome and candidate key. Disable blind SDK retries for uncertain paid image calls. If interrupted after submitting a request, mark it uncertain and reconcile before another paid attempt; do not promise exactly-once delivery. Use a single active worker per run and conditional S3 state updates to prevent overlapping resumes. Checkpoint completed work so resuming skips completed and approved images.

### 6. AgentCore Gateway and MCP

Implement the OpenAI editor as a Lambda target behind Gateway. Runtime uses a SigV4-authenticated MCP client to discover and call the tool; Gateway invokes Lambda with its service role. Lambda reads the secret and authorised S3 inputs and writes candidates to S3. It returns small metadata, not base64 image data.

Tool contract: generate_team_image(run_id, team_id, scene_id, attempt_id, editing_instructions). Return status, candidate S3 key, attempt ID, available usage and error details. Validate identifiers against the run manifest, enforce attempt ownership and prevent arbitrary S3 key access. Use the actual Gateway-discovered tool name.

Package Lambda with compatible Python dependencies, configure execution role, secret/bucket settings and a timeout suitable for image requests. Create Gateway in the AWS Console with IAM inbound authentication and attach the Lambda target with its tool schema. Verify the MCP list-tools and call-tool flow using a single pilot image. Do not assume the Gateway request timeout supports the chosen image model latency; test it and adapt if needed.

### 7. Deploy AgentCore Runtime

Use manual code deployment (ZIP if supported for the selected region/runtime configuration), with Linux-compatible dependencies for the required architecture; use WSL or appropriate cross-platform wheel packaging if needed. No CI/CD is planned. Configure the Runtime entry point, execution role, workspace bucket, Gateway endpoint and Claude model ID. Use IAM SigV4 from the laptop. Upload the package to the deployment prefix, create/update the Runtime via Console or Boto3 and verify a simple invocation and CloudWatch logs before triggering paid generation.

For a long batch, use Runtime-supported asynchronous task tracking and S3 progress checkpoints. Return a run ID to the launcher and poll progress. Verify session lifetime, timeout and background-task behavior; resume from saved state if a session ends. Do not hold a single synchronous request open for 54 images.

Official reference starting points: [AgentCore documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html), [Strands](https://strandsagents.com/), [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/what-is-bedrock.html), [OpenAI image generation](https://platform.openai.com/docs/guides/image-generation). Exact deployment settings and model IDs will be recorded here after account-level verification.

### 8. Local launcher and human review

Implement the local launcher to upload three inputs, confirm team/scene scope (not a budget), start the Runtime, display progress and running costs, and download candidates and reports. Start with a simple CLI. The proposed commands are:

```powershell
python run.py --sport afl --scenario spectacular-mark --input scenarios/spectacular-mark/input --team richmond
python status.py --run-id RUN_ID
python resume.py --run-id RUN_ID
python review.py --run-id RUN_ID
python correct.py --run-id RUN_ID
python export.py --run-id RUN_ID
```

All commands above are planned, not implemented. Full generation uses --all-teams after pilot approval.

Build a small HTML/CSS/JS interface served by a local Python process bound to localhost. Show original, team reference and candidate side by side, enlarge previews, display Claude's findings, filter by team/verdict, approve individually or explicitly bulk-approve, and enter correction feedback. Save decisions against immutable candidate IDs and download/export approved images only. No hosted UI, database or per-image blocking human interaction. Corrections target rejected images only and undergo Claude validation again. Publication to live platform remains separate and explicit.

### 9. Implementation checklist and acceptance tests

- [ ] Local Windows environment and account verification.
- [ ] Dedicated S3 workspace and OpenAI credentials.
- [ ] One successful local OpenAI image edit with compatible dimensions.
- [ ] Claude correctly identifies known-good and known-bad images.
- [ ] Local Strands agent handles three scenes, correction loop and running costs.
- [ ] Gateway/MCP Lambda tool invocation works with scoped IAM.
- [ ] Runtime deployment, logs and asynchronous progress verified.
- [ ] Local CLI, human review, feedback and approved-only export implemented.
- [ ] Test missing references, malformed validation JSON, transient validation failure, uncertain OpenAI timeout, attempt exhaustion, interruption/resume and duplicate invocation.
- [ ] Verify approved candidates cannot be overwritten by correction runs and no production assets are changed.
- [ ] Richmond pilot: three scenes, review and export.
- [ ] Full AFL rollout: 18 teams x three scenes, 54 human-approved outputs; report unresolved items rather than pretending the run is complete.

Proposed source layout: agent/ (runtime, workflow, prompts, validator, models, state, cost_tracker), tools/ (Gateway client, storage, editor), lambda/image_editor/, config/sports/afl/, ui/, scripts/, tests/, and root CLI entry points. Keep this README updated as commands become real and decisions are verified; no separate setup, deployment or test-plan Markdown documents.

**Current status:** planning and setup instructions only. No scripts have been implemented or AWS resources provisioned by this documentation update.
