# AFL Video Platform — Template Creation Agent

An AI agent designed to automate the creation of team-specific reference image templates for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform).

## Purpose

For each new video scenario, three default reference images are supplied. The agent creates a version of each image for every AFL team, adapting the player's guernsey, shorts and other visible uniform details to match approved team colours and kit references. The original pose, composition, background, camera angle, lighting and head mask should remain unchanged.

A complete AFL scenario targets **54 team-specific templates (18 teams × 3 images)**. The default images and existing approved team references remain unchanged.

## Using the agent — from the user's perspective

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
