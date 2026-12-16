import os
from strands import Agent
from strands.models import BedrockModel

def probe():
    model_id = os.environ["CLAUDE_MODEL_ID"]
    model = BedrockModel(model_id=model_id, region_name=os.environ["WORKSPACE_REGION"], max_tokens=100)
    agent = Agent(model=model, tools=[], callback_handler=None)
    result = agent("Reply with exactly: AFL Runtime ready")
    return {"model": model_id, "reply": str(result)}
