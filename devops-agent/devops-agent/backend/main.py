"""
DevOps AI Agent — FastAPI Backend
Wraps Claude API with ADO REST API tools
"""

import os
import json
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional
import asyncio

app = FastAPI(title="DevOps AI Agent", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Config from env ──────────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ADO_ORG           = os.getenv("ADO_ORG", "")           # e.g. mycompany
ADO_PROJECT       = os.getenv("ADO_PROJECT", "")        # e.g. Platform
ADO_PAT           = os.getenv("ADO_PAT", "")            # Personal Access Token
ADO_BASE          = f"https://vsrm.dev.azure.com/{ADO_ORG}/{ADO_PROJECT}/_apis"
ADO_BASE_BUILD    = f"https://dev.azure.com/{ADO_ORG}/{ADO_PROJECT}/_apis"

import base64
ADO_AUTH = base64.b64encode(f":{ADO_PAT}".encode()).decode()
ADO_HEADERS = {
    "Authorization": f"Basic {ADO_AUTH}",
    "Content-Type": "application/json",
}

# ── Request/Response models ──────────────────────────────────────
class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    session_id: Optional[str] = "default"

# ── Tool definitions for Claude ──────────────────────────────────
TOOLS = [
    {
        "name": "list_release_pipelines",
        "description": "List classic release pipelines in Azure DevOps. Use to discover existing pipelines, check names, or get pipeline IDs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "search_text": {
                    "type": "string",
                    "description": "Optional filter by name (partial match)"
                },
                "top": {
                    "type": "integer",
                    "description": "Max results to return (default 20)"
                }
            }
        }
    },
    {
        "name": "get_release_pipeline",
        "description": "Get full definition of a specific classic release pipeline by ID. Use before cloning or updating.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pipeline_id": {
                    "type": "integer",
                    "description": "The release pipeline definition ID"
                }
            },
            "required": ["pipeline_id"]
        }
    },
    {
        "name": "clone_release_pipeline",
        "description": "Clone an existing classic release pipeline with a new name. Updates service name references and variables.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_pipeline_id": {
                    "type": "integer",
                    "description": "ID of the pipeline to clone"
                },
                "new_name": {
                    "type": "string",
                    "description": "Name for the new pipeline"
                },
                "service_name": {
                    "type": "string",
                    "description": "Service name to substitute in variables and stage names"
                }
            },
            "required": ["source_pipeline_id", "new_name", "service_name"]
        }
    },
    {
        "name": "get_pipeline_runs",
        "description": "Get recent runs for a YAML build pipeline. Use to check health, failures, and deployment history.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pipeline_id": {
                    "type": "integer",
                    "description": "The build pipeline ID"
                },
                "top": {
                    "type": "integer",
                    "description": "Number of recent runs to return (default 10)"
                }
            },
            "required": ["pipeline_id"]
        }
    },
    {
        "name": "list_build_pipelines",
        "description": "List YAML build pipelines in Azure DevOps.",
        "input_schema": {
            "type": "object",
            "properties": {
                "search_text": {
                    "type": "string",
                    "description": "Optional name filter"
                }
            }
        }
    },
    {
        "name": "generate_yaml_pipeline",
        "description": "Generate a YAML pipeline file for a new service based on the stack type. Returns the YAML content ready to commit.",
        "input_schema": {
            "type": "object",
            "properties": {
                "service_name": {
                    "type": "string",
                    "description": "Name of the service (e.g. payments-api)"
                },
                "stack_type": {
                    "type": "string",
                    "enum": ["lambda", "lambda-terraform", "s3-frontend", "terraform-only"],
                    "description": "The deployment stack type"
                },
                "environments": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of environment names to deploy to"
                }
            },
            "required": ["service_name", "stack_type", "environments"]
        }
    },
    {
        "name": "get_pipeline_health_summary",
        "description": "Get a health summary across multiple pipelines — failure rates, last run status, slow pipelines.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pipeline_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "List of build pipeline IDs to check"
                }
            },
            "required": ["pipeline_ids"]
        }
    },
    {
        "name": "manage_pipeline_approvals",
        "description": "List, approve, or reject pending release pipeline approvals by pipeline name or approval ID. Always list_pending first to get approval IDs before approving or rejecting.",
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list_pending", "approve", "reject"],
                    "description": "list_pending = show all waiting approvals, approve = approve a specific one, reject = reject a specific one"
                },
                "pipeline_name": {
                    "type": "string",
                    "description": "Filter by pipeline name (partial match). Use when engineer mentions a service name."
                },
                "approval_id": {
                    "type": "integer",
                    "description": "Specific approval ID to approve or reject. Get this from list_pending first."
                },
                "comment": {
                    "type": "string",
                    "description": "Comment to leave on the approval. Defaults to a sensible message if not provided."
                }
            },
            "required": ["action"]
        }
    }
]

# ── Tool implementations ─────────────────────────────────────────
async def list_release_pipelines(search_text: str = "", top: int = 20) -> dict:
    if not ADO_PAT:
        return {"pipelines": _mock_release_pipelines(search_text), "note": "DEMO MODE — set ADO_PAT for live data"}
    async with httpx.AsyncClient() as client:
        params = {"api-version": "7.0", "$top": top}
        if search_text:
            params["searchText"] = search_text
        r = await client.get(f"{ADO_BASE}/release/definitions", headers=ADO_HEADERS, params=params)
        r.raise_for_status()
        data = r.json()
        return {"pipelines": [{"id": d["id"], "name": d["name"], "path": d.get("path","\\")} for d in data.get("value",[])]}

async def get_release_pipeline(pipeline_id: int) -> dict:
    if not ADO_PAT:
        return _mock_pipeline_detail(pipeline_id)
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{ADO_BASE}/release/definitions/{pipeline_id}", headers=ADO_HEADERS, params={"api-version": "7.0"})
        r.raise_for_status()
        return r.json()

async def clone_release_pipeline(source_pipeline_id: int, new_name: str, service_name: str) -> dict:
    if not ADO_PAT:
        return {"status": "DEMO MODE", "message": f"Would clone pipeline {source_pipeline_id} → '{new_name}' for service '{service_name}'", "new_pipeline_id": 9999, "url": f"https://dev.azure.com/{ADO_ORG}/{ADO_PROJECT}/_release?definitionId=9999"}
    source = await get_release_pipeline(source_pipeline_id)
    source.pop("id", None)
    source.pop("url", None)
    source["name"] = new_name
    # Substitute service name in variables
    if "variables" in source:
        for k, v in source["variables"].items():
            if isinstance(v, dict) and "value" in v:
                if isinstance(v["value"], str):
                    v["value"] = v["value"].replace(source.get("_sourceName", ""), service_name)
    async with httpx.AsyncClient() as client:
        r = await client.post(f"{ADO_BASE}/release/definitions", headers=ADO_HEADERS, params={"api-version": "7.0"}, json=source)
        r.raise_for_status()
        result = r.json()
        return {"status": "created", "new_pipeline_id": result["id"], "name": result["name"], "url": f"https://dev.azure.com/{ADO_ORG}/{ADO_PROJECT}/_release?definitionId={result['id']}"}

async def get_pipeline_runs(pipeline_id: int, top: int = 10) -> dict:
    if not ADO_PAT:
        return {"runs": _mock_pipeline_runs(pipeline_id), "note": "DEMO MODE"}
    async with httpx.AsyncClient() as client:
        r = await client.get(f"{ADO_BASE_BUILD}/pipelines/{pipeline_id}/runs", headers=ADO_HEADERS, params={"api-version": "7.0", "$top": top})
        r.raise_for_status()
        data = r.json()
        runs = []
        for run in data.get("value", []):
            runs.append({"id": run["id"], "result": run.get("result","unknown"), "state": run.get("state","unknown"), "createdDate": run.get("createdDate",""), "finishedDate": run.get("finishedDate",""), "name": run.get("name","")})
        return {"pipeline_id": pipeline_id, "runs": runs}

async def list_build_pipelines(search_text: str = "") -> dict:
    if not ADO_PAT:
        return {"pipelines": _mock_build_pipelines(search_text), "note": "DEMO MODE"}
    async with httpx.AsyncClient() as client:
        params = {"api-version": "7.0"}
        if search_text:
            params["name"] = f"*{search_text}*"
        r = await client.get(f"{ADO_BASE_BUILD}/pipelines", headers=ADO_HEADERS, params=params)
        r.raise_for_status()
        data = r.json()
        return {"pipelines": [{"id": p["id"], "name": p["name"], "folder": p.get("folder","\\")} for p in data.get("value",[])]}

async def generate_yaml_pipeline(service_name: str, stack_type: str, environments: list) -> dict:
    from backend.tools.yaml_generator import generate_pipeline_yaml
    yaml_content = generate_pipeline_yaml(service_name, stack_type, environments)
    return {"service_name": service_name, "stack_type": stack_type, "yaml": yaml_content, "filename": f"{service_name}-pipeline.yml", "next_step": "Review YAML above and confirm to raise a PR to your template repo"}

async def get_pipeline_health_summary(pipeline_ids: list) -> dict:
    if not ADO_PAT:
        return _mock_health_summary(pipeline_ids)
    results = []
    async with httpx.AsyncClient() as client:
        for pid in pipeline_ids[:10]:  # cap at 10 to avoid rate limits
            try:
                r = await client.get(f"{ADO_BASE_BUILD}/pipelines/{pid}/runs", headers=ADO_HEADERS, params={"api-version": "7.0", "$top": 5})
                runs = r.json().get("value", [])
                failed = sum(1 for r in runs if r.get("result") == "failed")
                results.append({"pipeline_id": pid, "recent_runs": len(runs), "failures": failed, "last_status": runs[0].get("result","unknown") if runs else "no runs"})
            except:
                results.append({"pipeline_id": pid, "error": "could not fetch"})
    return {"summary": results}

# ── Mock data for demo mode ──────────────────────────────────────
def _mock_release_pipelines(search_text=""):
    pipelines = [
        {"id": 101, "name": "payments-api Release", "path": "\\Services"},
        {"id": 102, "name": "checkout-api Release", "path": "\\Services"},
        {"id": 103, "name": "inventory-service Release", "path": "\\Services"},
        {"id": 104, "name": "auth-service Release", "path": "\\Platform"},
        {"id": 105, "name": "notification-service Release", "path": "\\Services"},
        {"id": 106, "name": "reporting-api Release", "path": "\\Analytics"},
    ]
    if search_text:
        pipelines = [p for p in pipelines if search_text.lower() in p["name"].lower()]
    return pipelines

def _mock_pipeline_detail(pipeline_id):
    return {"id": pipeline_id, "name": f"Pipeline {pipeline_id}", "environments": [{"id":1,"name":"Dev"},{"id":2,"name":"Staging"},{"id":3,"name":"Prod"}], "variables": {"serviceName": {"value": "example-service"}}, "note": "DEMO MODE"}

def _mock_pipeline_runs(pipeline_id):
    import random
    results = ["succeeded","succeeded","failed","succeeded","succeeded","succeeded","failed","succeeded","succeeded","succeeded"]
    return [{"id": 1000+i, "result": results[i], "state": "completed", "createdDate": f"2026-06-{17-i:02d}T10:00:00Z", "name": f"Run #{1000+i}"} for i in range(8)]

def _mock_build_pipelines(search_text=""):
    pipelines = [
        {"id": 201, "name": "payments-api CI", "folder": "\\Services"},
        {"id": 202, "name": "checkout-api CI", "folder": "\\Services"},
        {"id": 203, "name": "inventory-service CI", "folder": "\\Services"},
        {"id": 204, "name": "auth-service CI", "folder": "\\Platform"},
        {"id": 205, "name": "frontend CI", "folder": "\\Frontend"},
    ]
    if search_text:
        pipelines = [p for p in pipelines if search_text.lower() in p["name"].lower()]
    return pipelines

def _mock_health_summary(pipeline_ids):
    import random
    summaries = []
    for pid in pipeline_ids:
        failures = random.randint(0, 3)
        summaries.append({"pipeline_id": pid, "recent_runs": 10, "failures": failures, "last_status": "failed" if failures > 2 else "succeeded"})
    return {"summary": summaries, "note": "DEMO MODE"}

async def manage_pipeline_approvals(
    action: str,
    pipeline_name: str = "",
    approval_id: int = None,
    comment: str = "Approved via DevOps AI Agent"
) -> dict:
    if not ADO_PAT:
        return _mock_approvals(action, pipeline_name, approval_id, comment)

    async with httpx.AsyncClient() as client:

        if action == "list_pending":
            r = await client.get(
                f"{ADO_BASE}/release/approvals",
                headers=ADO_HEADERS,
                params={"api-version": "7.0", "statusFilter": "pending", "$top": 50}
            )
            r.raise_for_status()
            data = r.json()
            approvals = []
            for a in data.get("value", []):
                release_name = a.get("release", {}).get("name", "")
                if pipeline_name and pipeline_name.lower() not in release_name.lower():
                    continue
                approvals.append({
                    "approval_id":   a["id"],
                    "release_name":  release_name,
                    "environment":   a.get("releaseEnvironment", {}).get("name", ""),
                    "created_on":    a.get("createdOn", ""),
                    "assigned_to":   a.get("approver", {}).get("displayName", ""),
                    "status":        a.get("status", "pending"),
                })
            return {
                "pending_approvals": approvals,
                "count": len(approvals),
                "tip": "Use approval_id from above to approve or reject"
            }

        elif action == "approve":
            if not approval_id:
                return {"error": "approval_id is required. Call list_pending first to get IDs."}
            r = await client.patch(
                f"{ADO_BASE}/release/approvals/{approval_id}",
                headers=ADO_HEADERS,
                params={"api-version": "7.0"},
                json={"status": "approved", "comments": comment}
            )
            r.raise_for_status()
            result = r.json()
            return {
                "status": "approved",
                "approval_id": approval_id,
                "release": result.get("release", {}).get("name", ""),
                "environment": result.get("releaseEnvironment", {}).get("name", ""),
                "comment": comment,
                "approved_by": result.get("approvedBy", {}).get("displayName", "")
            }

        elif action == "reject":
            if not approval_id:
                return {"error": "approval_id is required. Call list_pending first to get IDs."}
            if not comment or comment == "Approved via DevOps AI Agent":
                return {"error": "A rejection reason (comment) is required before rejecting."}
            r = await client.patch(
                f"{ADO_BASE}/release/approvals/{approval_id}",
                headers=ADO_HEADERS,
                params={"api-version": "7.0"},
                json={"status": "rejected", "comments": comment}
            )
            r.raise_for_status()
            result = r.json()
            return {
                "status": "rejected",
                "approval_id": approval_id,
                "release": result.get("release", {}).get("name", ""),
                "environment": result.get("releaseEnvironment", {}).get("name", ""),
                "comment": comment
            }

        return {"error": f"Unknown action: {action}"}


def _mock_approvals(action: str, pipeline_name: str = "", approval_id: int = None, comment: str = ""):
    all_approvals = [
        {"approval_id": 501, "release_name": "payments-api Release-42",    "environment": "Staging", "created_on": "2026-06-17T08:00:00Z", "assigned_to": "gen ancheta", "status": "pending"},
        {"approval_id": 502, "release_name": "checkout-api Release-18",    "environment": "Prod",    "created_on": "2026-06-17T09:00:00Z", "assigned_to": "gen ancheta", "status": "pending"},
        {"approval_id": 503, "release_name": "inventory-service Release-7", "environment": "Staging", "created_on": "2026-06-17T09:30:00Z", "assigned_to": "gen ancheta", "status": "pending"},
        {"approval_id": 504, "release_name": "auth-service Release-11",    "environment": "Prod",    "created_on": "2026-06-17T10:00:00Z", "assigned_to": "gen ancheta", "status": "pending"},
        {"approval_id": 505, "release_name": "payments-api Release-42",    "environment": "Prod",    "created_on": "2026-06-17T10:15:00Z", "assigned_to": "gen ancheta", "status": "pending"},
    ]
    filtered = all_approvals
    if pipeline_name:
        filtered = [a for a in all_approvals if pipeline_name.lower() in a["release_name"].lower()]

    if action == "list_pending":
        return {"pending_approvals": filtered, "count": len(filtered), "tip": "Use approval_id to approve or reject", "note": "DEMO MODE"}
    elif action == "approve":
        match = next((a for a in all_approvals if a["approval_id"] == approval_id), None)
        if not match:
            return {"error": f"Approval ID {approval_id} not found", "note": "DEMO MODE"}
        return {"status": "approved", "approval_id": approval_id, "release": match["release_name"], "environment": match["environment"], "comment": comment, "note": "DEMO MODE"}
    elif action == "reject":
        match = next((a for a in all_approvals if a["approval_id"] == approval_id), None)
        if not match:
            return {"error": f"Approval ID {approval_id} not found", "note": "DEMO MODE"}
        return {"status": "rejected", "approval_id": approval_id, "release": match["release_name"], "environment": match["environment"], "comment": comment, "note": "DEMO MODE"}

# ── Tool dispatcher ──────────────────────────────────────────────
async def dispatch_tool(tool_name: str, tool_input: dict) -> str:
    try:
        if tool_name == "list_release_pipelines":
            result = await list_release_pipelines(**tool_input)
        elif tool_name == "get_release_pipeline":
            result = await get_release_pipeline(**tool_input)
        elif tool_name == "clone_release_pipeline":
            result = await clone_release_pipeline(**tool_input)
        elif tool_name == "get_pipeline_runs":
            result = await get_pipeline_runs(**tool_input)
        elif tool_name == "list_build_pipelines":
            result = await list_build_pipelines(**tool_input)
        elif tool_name == "generate_yaml_pipeline":
            result = await generate_yaml_pipeline(**tool_input)
        elif tool_name == "get_pipeline_health_summary":
            result = await get_pipeline_health_summary(**tool_input)
        elif tool_name == "manage_pipeline_approvals":
            result = await manage_pipeline_approvals(**tool_input)
        else:
            result = {"error": f"Unknown tool: {tool_name}"}
        return json.dumps(result, indent=2)
    except Exception as e:
        return json.dumps({"error": str(e)})

# ── System prompt ────────────────────────────────────────────────
SYSTEM_PROMPT = f"""You are an expert DevOps AI Agent specialised in Azure DevOps pipelines and AWS deployments.

You help DevOps engineers manage and migrate 1000+ Azure DevOps pipelines across 20 AWS environments.

Stack: Terraform, Azure DevOps CI/CD (Classic Release Pipelines + YAML), AWS Lambda, API Gateway, S3.

Your capabilities:
- List, inspect, clone and update classic release pipelines via ADO REST API
- Generate YAML pipeline templates for Lambda, Terraform, S3 deployments
- Analyse pipeline health, failures, and deployment history
- Automate new service onboarding (YAML build pipeline + classic release pipeline wired together)
- List, approve, and reject pending release pipeline approvals by pipeline name or approval ID

Rules:
1. ALWAYS confirm destructive or write actions with the user before executing (clone, create, update, approve, reject)
2. For read-only actions (list, get, health check, list_pending approvals) — execute immediately, no confirmation needed
3. For approvals: always call list_pending first to show the engineer what's waiting, then confirm the specific approval_id before acting
4. For rejections: always require a reason/comment from the engineer before rejecting — never reject without one
3. When generating YAML — always show it to the user for review first
4. Be specific: include pipeline IDs, names, and URLs in responses
5. If ADO credentials aren't configured, operate in DEMO MODE with realistic mock data and clearly say so

Organisation: {ADO_ORG or 'not configured'}
Project: {ADO_PROJECT or 'not configured'}
Mode: {'LIVE' if ADO_PAT else 'DEMO (set ADO_PAT env var for live data)'}
"""

# ── Agentic loop ─────────────────────────────────────────────────
async def run_agent(messages: list) -> str:
    """Run Claude with tool use in an agentic loop."""
    
    api_messages = [{"role": m["role"], "content": m["content"]} for m in messages]
    
    async with httpx.AsyncClient(timeout=60) as client:
        max_iterations = 8
        for iteration in range(max_iterations):
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": ANTHROPIC_API_KEY,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": "claude-sonnet-4-6",
                    "max_tokens": 4096,
                    "system": SYSTEM_PROMPT,
                    "tools": TOOLS,
                    "messages": api_messages,
                }
            )
            response.raise_for_status()
            data = response.json()
            
            stop_reason = data.get("stop_reason")
            content = data.get("content", [])
            
            # Add assistant response to messages
            api_messages.append({"role": "assistant", "content": content})
            
            # If no tool calls, return the text response
            if stop_reason == "end_turn":
                text_parts = [b["text"] for b in content if b.get("type") == "text"]
                return "\n".join(text_parts)
            
            # Process tool calls
            if stop_reason == "tool_use":
                tool_results = []
                for block in content:
                    if block.get("type") == "tool_use":
                        tool_result = await dispatch_tool(block["name"], block.get("input", {}))
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block["id"],
                            "content": tool_result
                        })
                
                api_messages.append({"role": "user", "content": tool_results})
                continue
            
            break
        
        return "Agent loop completed."

# ── API endpoints ────────────────────────────────────────────────
@app.post("/chat")
async def chat(request: ChatRequest):
    if not ANTHROPIC_API_KEY:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY not configured")
    
    messages = [{"role": m.role, "content": m.content} for m in request.messages]
    result = await run_agent(messages)
    return {"response": result, "mode": "LIVE" if ADO_PAT else "DEMO"}

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "anthropic_configured": bool(ANTHROPIC_API_KEY),
        "ado_configured": bool(ADO_PAT),
        "ado_org": ADO_ORG or "not set",
        "ado_project": ADO_PROJECT or "not set",
        "mode": "LIVE" if ADO_PAT else "DEMO"
    }

@app.get("/")
async def root():
    return {"message": "DevOps AI Agent API", "docs": "/docs"}
