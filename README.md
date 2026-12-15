# AFL Video Platform — Template Creation Agent

An AI agent designed to automate the creation of team-specific reference image templates for the [AFL Video Platform](https://github.com/rorygleeson/afl-video-platform).

## Purpose

For each new video scenario, three default reference images are supplied. The agent creates a version of each image for every AFL team, adapting the player's guernsey, shorts and other visible uniform details to match the team's approved colours and kit references. The original pose, composition, background, camera angle and head mask should remain unchanged.

## Planned workflow

1. Accept a scenario name and three default reference images.
2. Retrieve approved team uniform references.
3. Generate team-specific image variations using OpenAI image generation.
4. Use Claude's visual reasoning to inspect each result and request corrections where required, within configured retry and cost limits.
5. Save candidate images and validation results for human approval before publication.

A complete AFL scenario targets 54 team-specific templates (18 teams × 3 images).

## Planned technology

Python, Strands Agents, AWS Bedrock AgentCore Runtime and Gateway (MCP), Claude via Amazon Bedrock, OpenAI Image API and Amazon S3. Development and deployment will initially be manual, using local tools, the AWS CLI and AWS Console.

This is a standalone internal content creation tool, separate from the existing AFL Video Platform. The design is intended to support additional sports in the future.

**Status:** Initial project planning; implementation has not yet started.
