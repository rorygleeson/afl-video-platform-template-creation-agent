"""Connectivity probes and bounded sequential Richmond pilot; validation not enabled."""
import os
import re
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from agent.strands_agent import probe
from tools.gateway_client import GatewayClient

app = BedrockAgentCoreApp()

@app.entrypoint
def invoke(payload):
    operation = payload.get("operation")
    if operation == "health":
        return {"status": "SUCCESS", "operation": operation}
    if operation == "claude":
        return {"status": "SUCCESS", "operation": operation, **probe()}
    if operation == "discover":
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        return {"status": "SUCCESS", "operation": operation, **client.discover()}
    if operation == "generate_team_set":
        run = payload.get("run_id")
        if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
            return {"status": "REJECTED", "reason": "Invalid pilot run ID"}
        if payload.get("team_id") != "richmond" or payload.get("scenario_id") != "pilot":
            return {"status": "REJECTED", "reason": "Only Richmond pilot is enabled"}
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        results = {}
        for scene in ("scene1", "scene2", "scene3"):
            arguments = {"scenario_id": "pilot", "run_id": run,
                         "team_id": "richmond", "scene_id": scene,
                         "attempt_id": "attempt-1",
                         "editing_instructions": "Match the approved Richmond kit reference."}
            try:
                response = client.generate_team_image(arguments)
                import json
                result = json.loads(response["content"][0]["text"])
                if response.get("isError") or not isinstance(result, dict):
                    raise ValueError("Invalid MCP result")
                results[scene] = result
            except Exception as exc:
                results[scene] = {"status": "UNCERTAIN", "error_type": type(exc).__name__}
            # Stop on any unsuccessful attempt; do not incur further charges.
            if results[scene].get("status") != "SUCCESS":
                break
        return {"status": "SUCCESS" if len(results) == 3 and all(
                    r.get("status") == "SUCCESS" for r in results.values()) else "INCOMPLETE",
                "operation": operation, "run_id": run, "results": results}
    if operation == "image_smoke":
        run = payload.get("run_id")
        if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
            return {"status": "REJECTED", "reason": "Invalid smoke-test run ID"}
        # Fixed scope: one Richmond scene, one authorized attempt, existing manifest.
        arguments = {"scenario_id": "smoke-test", "run_id": run,
                     "team_id": "richmond", "scene_id": "scene1",
                     "attempt_id": "attempt-1",
                     "editing_instructions": "Match the approved Richmond kit reference."}
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        try:
            result = client.generate_team_image(arguments)
        except Exception as exc:
            # A timeout may leave an in-flight paid request. Never retry automatically.
            return {"status": "UNCERTAIN", "operation": operation,
                    "run_id": run, "error_type": type(exc).__name__}
        return {"status": "MCP_ERROR" if result.get("isError") else "MCP_RETURNED",
                "operation": operation, "run_id": run, "mcp_result": result}
    return {"status": "REJECTED", "reason": "Use health, claude, discover, image_smoke or generate_team_set"}

if __name__ == "__main__":
    app.run()
