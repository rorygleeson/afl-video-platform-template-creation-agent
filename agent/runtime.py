"""First milestone: no image generation or arbitrary prompts are enabled."""
import os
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
    return {"status": "REJECTED", "reason": "Use health, claude or discover"}

if __name__ == "__main__":
    app.run()
