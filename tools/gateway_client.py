"""Signed MCP JSON-RPC transport for discovery and bounded tool calls."""
import json
import urllib.request
import urllib.error
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

class GatewayClient:
    def __init__(self, url, region):
        self.url, self.region = url, region
        self.session = boto3.Session(region_name=region)
        self.version = "2025-11-25"
        self.session_id = None
        self.counter = 0

    def request(self, method, params=None, notification=False, timeout=30):
        self.counter += 1
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notification:
            body["id"] = self.counter
        data = json.dumps(body).encode()
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": self.version}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        creds = self.session.get_credentials().get_frozen_credentials()
        request = AWSRequest(method="POST", url=self.url, data=data, headers=headers)
        SigV4Auth(creds, "bedrock-agentcore", self.region).add_auth(request)
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    self.url, data=data, headers=dict(request.headers), method="POST"), timeout=timeout) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Gateway HTTP {exc.code}") from None
        if notification and not raw:
            return None
        if "text/event-stream" in content_type:
            messages = [json.loads(line[5:].strip()) for line in raw.decode().splitlines()
                        if line.startswith("data:")]
            result = next((m for m in messages if m.get("id") == body.get("id")), None)
            if result is None:
                raise RuntimeError("No matching MCP response")
        else:
            result = json.loads(raw)
        if "error" in result:
            raise RuntimeError(f"MCP error {result['error'].get('code')}")
        if result.get("id") != body.get("id"):
            raise RuntimeError("MCP response ID mismatch")
        return result.get("result")

    def discover(self):
        info = self.request("initialize", {"protocolVersion": self.version,
                            "capabilities": {}, "clientInfo": {"name": "afl-template-agent", "version": "0.1"}})
        self.version = info["protocolVersion"]
        self.request("notifications/initialized", notification=True)
        tools, cursor = [], None
        while True:
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(page["tools"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return {"protocol_version": self.version,
                "tools": [{"name": t["name"], "inputSchema": t.get("inputSchema")} for t in tools]}

    def generate_team_image(self, arguments):
        expected = "image-editor___generate_team_image"
        discovery = self.discover()
        if not any(tool["name"] == expected for tool in discovery["tools"]):
            raise RuntimeError("Expected image editing tool not discovered")
        # The Lambda timeout is 300 seconds. Do not automatically retry a paid call.
        result = self.request("tools/call", {"name": expected, "arguments": arguments},
                              timeout=330)
        if not isinstance(result, dict):
            raise RuntimeError("Unexpected MCP tool result")
        return result
