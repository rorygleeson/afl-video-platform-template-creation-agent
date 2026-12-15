# AFL Video Platform — Template Creation Agent

An AI agent designed to automate the creation of team-specific reference image templates for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform).

## Purpose

For each new video scenario, three default reference images are supplied. The agent creates a version of each image for every AFL team, adapting the player's guernsey, shorts and other visible uniform details to match approved team colours and kit references. The original pose, composition, background, camera angle, lighting and head mask should remain unchanged.

A complete AFL scenario targets **54 team-specific templates (18 teams × 3 images)**. The default images and existing approved team references remain unchanged.

## High-level workflow

![Template creation and review workflow](docs/template-creation-workflow.svg)

The Strands agent uses Claude for reasoning and visual quality assessment, and invokes OpenAI image editing as a specialist tool. It works through each configured team and each of the three scenes. A single candidate is reviewed before another paid attempt is authorised.

| Step | Responsibility | Description |
|---|---|---|
| 1. Supply scenario | User | Provide the scenario name, sport and three approved default images. |
| 2. Prepare work | Agent | Load the team list, approved kit references and editing rules. Build the team × scene work list. Missing references are flagged for review rather than guessed. |
| 3. Generate candidate | OpenAI image tool | Edit the default scene using the selected team's reference artwork and instructions. Only the intended uniform details should change. |
| 4. Review candidate | Claude | Compare the original scene, approved team reference and generated image. Assess kit accuracy, composition preservation and unwanted artefacts. Return a structured verdict, issues and correction instructions. |
| 5. Correct or accept | Agent | If the candidate passes, save it for human approval. Otherwise use the review findings to request a corrected edit, provided the retry and spending limits permit it. Recheck every corrected candidate. |
| 6. Handle exceptions | Agent | If the budget or attempt limit is reached, references are insufficient, or a request outcome is uncertain, stop the affected work and record it as needing review. Never blindly repeat an uncertain paid request. A run-wide budget stop prevents further paid generation. |
| 7. Report results | Agent | Save candidates and review findings, including team, scene, attempt count, verdict and estimated or recorded cost. Identify missing or unresolved images. |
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
