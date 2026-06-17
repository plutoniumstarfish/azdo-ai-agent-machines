# DevOps AI Agent

AI-powered agent for managing 1000+ Azure DevOps pipelines across 20 AWS environments.

**Stack:** Claude AI · FastAPI · Azure DevOps REST API · Docker

---

## Quick Start (Your Lenovo i5)

### Prerequisites
- Docker Desktop installed
- Anthropic API key → https://console.anthropic.com/

### 1. Clone & configure
```bash
git clone <your-repo>
cd devops-agent

cp .env.example .env
# Edit .env — add your ANTHROPIC_API_KEY at minimum
```

### 2. Start in DEMO mode (no ADO credentials needed)
```bash
docker compose up --build
```

### 3. Open the UI
- **Web UI:** http://localhost:3000
- **API docs:** http://localhost:8000/docs
- **Health check:** http://localhost:8000/health

---

## Connecting to Live Azure DevOps

Edit `.env` and add your ADO credentials:

```env
ADO_ORG=mycompany
ADO_PROJECT=Platform
ADO_PAT=your-personal-access-token
```

**PAT Permissions required:**
- Release: Read, Write & Execute
- Build: Read & Execute
- Code: Read & Write

Restart: `docker compose restart agent-api`

The UI badge will change from **DEMO** → **LIVE**

---

## What the Agent Can Do

| Command | Example |
|---|---|
| List pipelines | "List all release pipelines" |
| Health check | "Check health of build pipelines 201, 202, 203" |
| Generate YAML | "Generate YAML for payments-api using Lambda + Terraform, deploy to dev, staging, prod" |
| Clone pipeline | "Clone release pipeline 101 for new service checkout-api" |
| Analyse failures | "Get last 10 runs for pipeline 201 and tell me what's failing" |
| Onboard service | "Onboard inventory-api — Lambda stack, all 20 environments" |

---

## Project Structure

```
devops-agent/
├── backend/
│   ├── main.py              # FastAPI app + Claude agent loop
│   └── tools/
│       └── yaml_generator.py  # YAML pipeline templates
├── frontend/
│   └── index.html           # Web UI (no build step needed)
├── docker/
│   └── nginx.conf           # UI server config
├── docker-compose.yml
├── Dockerfile
└── .env.example
```

---

## Architecture

```
Browser (localhost:3000)
    ↓ HTTP
Nginx → Frontend (index.html)
    ↓ /api proxy
FastAPI Agent (localhost:8000)
    ↓ Anthropic API
Claude claude-sonnet-4-6 (cloud)
    ↓ Tool calls
ADO REST API + YAML Generator
    ↓
Azure DevOps + AWS
```

---

## Deploy to Azure Container Apps (Team Use)

```bash
# Build & push image
az acr build --registry myregistry --image devops-agent:latest .

# Deploy
az containerapp create \
  --name devops-agent \
  --resource-group rg-devops-tools \
  --image myregistry.azurecr.io/devops-agent:latest \
  --env-vars ANTHROPIC_API_KEY=secretref:anthropic-key \
             ADO_ORG=mycompany \
             ADO_PROJECT=Platform \
             ADO_PAT=secretref:ado-pat \
  --ingress external --target-port 8000
```

---

## Extending the Agent

To add a new tool:

1. Add tool definition to `TOOLS` list in `backend/main.py`
2. Implement the function 
3. Add it to the `dispatch_tool()` function
4. Restart: `docker compose restart agent-api`
