# 3D Model & Print

This project is an AI-assisted 3D printing workflow. It lets a user request a 3D print design from a web app, have a laptop-side agent generate a CAD model, review the result, approve or revise it, and then export/slice and submit it for printing.

The app supports two modes:
- Approval mode (default): user reviews each design before printing.
- One-shot mode: set `REQUIRE_APPROVALS=false` to skip approval after the model is generated.

## What you need before setup

Install these tools on your machine:
- Node.js 20+
- Python 3.11+
- Git
- Optional but recommended for real CAD/slicing:
  - FreeCAD (`freecadcmd`)
  - PrusaSlicer (`prusaslicer`)
- Azure CLI if you want to deploy to Azure

## 1) Clone the repo

```bash
git clone https://github.com/foz1284/3dModelAndPrint.git
cd 3dModelAndPrint
```

## 2) Install Node dependencies

```bash
npm install
```

This installs the web server dependencies used by the Express app.

## 3) Install Python dependencies for the laptop agent

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r agent/requirements.txt
```

## 4) Create your environment file

Copy the sample file and edit the values.

```bash
cp .env.example .env
```

Open `.env` and set values like this:

```env
PORT=8080
REQUIRE_APPROVALS=true
AGENT_API_KEY=change-this-to-a-secret-long-random-string
BASE_URL=http://localhost:8080
AGENT_ID=laptop-agent
WORKSPACE=./workspace
PRUSA_CONNECT_API_KEY=
AZURE_STORAGE_CONNECTION_STRING=
AZURE_STORAGE_CONTAINER=artifacts
```

Important notes:
- `AGENT_API_KEY` must match the key used by the laptop agent.
- Use a long random secret in real deployments.
- Leave `PRUSA_CONNECT_API_KEY` blank if you are not yet connected to Prusa Connect.
- Leave Azure values blank until you configure Azure Blob Storage.

## 5) Start the web app

Run the app from the repo root:

```bash
npm start
```

The app should start at:

```text
http://localhost:8080
```

You can test the app by opening the URL in a browser. It will show a simple interface for creating design requests.

## 6) Start the laptop agent

In a second terminal, run:

```bash
source .venv/bin/activate
python3 agent/laptop_agent.py
```

On Windows:

```powershell
.\.venv\Scripts\python agent/laptop_agent.py
```

The agent reads the same `.env` file as the web app, so `AGENT_API_KEY` stays in sync.

This runs the laptop automation service, which:
- polls the web app for new jobs
- creates a model from the prompt
- posts render previews back to the app
- waits for approval or runs one-shot processing
- exports STL/G-code if approved
- submits a print job when configured

## 7) Use the app

1. Open http://localhost:8080
2. Enter a design brief, for example:
   - "A phone stand with cable routing and a rounded base"
   - "A custom wall hook with a hidden screw mount"
   - "A minimalist desk organizer with slots"
3. Click Submit request.
4. The laptop agent will pick it up and start the workflow.
5. Review generated previews on the site.
6. Use the approval controls to:
   - approve the model
   - request a revision
   - trigger print export
7. If one-shot mode is enabled, approval is skipped automatically.

## 8) Switch to one-shot mode

Set this in your `.env` file:

```env
REQUIRE_APPROVALS=false
```

Then restart the web app. The workflow will skip the approval step and proceed directly from generation to export.

## 9) Real CAD + slicer setup

If you install FreeCAD and PrusaSlicer locally, the laptop agent will call them automatically using CLI commands like:

```bash
freecadcmd -c /path/to/generate_model.py
prusaslicer /path/to/model.stl --output /path/to/output.gcode
```

If they are not installed, the app falls back to placeholder STL/G-code files so the workflow still runs for local testing.

FreeCAD's installer on Windows does not add `freecadcmd` to `PATH`. The agent looks in `Program Files\FreeCAD*\bin` automatically, or you can point it at a specific install:

```env
FREECAD_CMD=C:\Program Files\FreeCAD 1.1\bin\freecadcmd.exe
```

PrusaSlicer is found the same way (`Program Files\Prusa3D\PrusaSlicer*`), or set `PRUSASLICER_CMD`. Tell it which printer, print and filament profiles to slice with, using the names exactly as they appear in PrusaSlicer's top-right dropdowns:

```env
PRUSASLICER_PRINTER_PROFILE=Original Prusa MK4 Input Shaper 0.4 nozzle
PRUSASLICER_PRINT_PROFILE=0.20mm SPEED @MK4IS 0.4
PRUSASLICER_MATERIAL_PROFILE=Prusament PLA @PGIS
```

Your own saved presets work too. For full control, export a config from PrusaSlicer (File > Export > Export Config) and set `PRUSASLICER_CONFIG` to that `.ini`; it is applied on top of the profiles. Without any profile, PrusaSlicer slices with generic defaults that will not match your printer. Profiles that use binary G-code (MK4, XL, MINI) produce `output.bgcode`. Keep `PRINTER_BED_X/Y/Z` in line with your printer so oversized designs are rejected before slicing.

### AI model generation (Azure OpenAI)

Without Azure OpenAI the agent produces a placeholder block. To generate models from the prompt:

1. Create an Azure OpenAI resource and deploy a strong coding model (for example a GPT-4.1 or newer deployment).
2. Fill in `.env`:

```env
AZURE_OPENAI_ENDPOINT=https://<resource-name>.openai.azure.com
AZURE_OPENAI_API_KEY=<key>
AZURE_OPENAI_DEPLOYMENT=<deployment-name>
```

3. Restart the agent. Its startup log should say `Azure OpenAI: configured`.

For each job the agent asks the model for a FreeCAD script, checks it, runs it in `freecadcmd`, and validates the result (valid closed solid, non-zero volume, fits the `PRINTER_BED_*` build volume). Failures are sent back to the model for repair, up to `MODEL_MAX_ATTEMPTS` times. Revisions send the previous script plus the change request so the model edits rather than starts over.

Each successful model is uploaded to the web app as STL, STEP, the FreeCAD script, and three PNG previews; the web page also has an interactive 3D viewer. Every attempt is kept under `workspace/<job-id>/v<n>/` for debugging.

Generated scripts are influenced by whatever users type into the web app, so they are treated as untrusted: only `math`, `Part` and a few FreeCAD types may be used, file and document access is blocked, and the script runs with restricted builtins (`agent/code_safety.py`, `agent/freecad_harness.py`). This is defence in depth, not a full sandbox. Keep the web app private or add login before exposing it to the internet.

### Printing via Prusa Connect

Set `PRUSA_CONNECT_API_KEY` to your printer's Prusa Connect API key. In Prusa Connect open the printer, go to **Settings**, and use **Add printer to PrusaSlicer** to show it; if you already send prints from PrusaSlicer through a "PrusaConnect" physical printer, it is the same key. After slicing, the agent uploads the file and, with `PRUSA_CONNECT_AUTO_START=true`, starts the print immediately. Set it to `false` to upload only and start from Connect or the printer.

Things to know:
- Auto start means an approved design starts printing straight away. Keep the bed clear and the profile's filament loaded whenever the agent is running.
- This key-based API can upload and start prints but cannot read printer state, so there is no pre-flight readiness check and the web app shows `printing` without live progress. Follow progress in Prusa Connect.
- Placeholder models (no Azure OpenAI) and placeholder G-code (no PrusaSlicer) are never sent to the printer.
- The upload uses the same legacy Connect API as PrusaSlicer's API-key physical printers. It is not officially documented and could change.

## 10) Azure deployment setup

The repo is structured to be deployable to Azure App Service. Follow these steps.

### Step A: Create a resource group

```bash
az group create --name rg-3dmodelandprint --location eastus
```

### Step B: Create a storage account for artifacts

```bash
az storage account create \
  --name <storageaccountname> \
  --resource-group rg-3dmodelandprint \
  --location eastus \
  --sku Standard_LRS
```

Choose a globally unique storage account name. Keep it lowercase and no spaces.

### Step C: Create the web app

```bash
az webapp up \
  --name <app-name> \
  --resource-group rg-3dmodelandprint \
  --runtime "NODE|20-lts" \
  --location eastus
```

### Step D: Get the storage connection string

```bash
az storage account show-connection-string \
  --name <storageaccountname> \
  --resource-group rg-3dmodelandprint
```

Copy the connection string value.

### Step E: Configure app settings in Azure

```bash
az webapp config appsettings set \
  --name <app-name> \
  --resource-group rg-3dmodelandprint \
  --settings \
    PORT=8080 \
    REQUIRE_APPROVALS=true \
    AGENT_API_KEY='<your-long-secret>' \
    AZURE_STORAGE_CONNECTION_STRING='<your-storage-connection-string>' \
    AZURE_STORAGE_CONTAINER=artifacts
```

### Step F: Deploy the app

From the repo root:

```bash
az webapp deploy \
  --resource-group rg-3dmodelandprint \
  --name <app-name> \
  --src-path . \
  --type zip
```

Then open the default Azure URL for the web app.

## 11) Production architecture recommendations

For a production deployment, the project is designed to evolve in this direction:

- Azure App Service hosts the web app
- Azure Blob Storage stores STL, G-code, and preview images
- SQLite is fine for local/dev use; Azure PostgreSQL is recommended for production
- Laptop agent runs on a trusted machine inside your local network or secured VM
- Use HTTPS and an API key or signed token between the app and the laptop agent
- Use Azure Key Vault for secrets like `AGENT_API_KEY`, `PRUSA_CONNECT_API_KEY`, and Azure connection strings

## 12) Best next upgrades for a real deployment

Recommended next steps:
1. Replace SQLite with Azure PostgreSQL or Azure SQL
2. Add user login and job ownership
3. Add Azure Key Vault secret handling
4. Add real CAD generation service integration
5. Add real Prusa Connect API integration
6. Add artifact uploads to Blob Storage for STL and G-code
7. Add queueing with Azure Service Bus for scalable job handling

## 13) Project structure

- `server.js` – main web backend and job API
- `public/` – web UI assets
- `agent/laptop_agent.py` – laptop-side automation worker
- `.env.example` – environment template
- `infra/main.bicep` – Azure infrastructure starter template
- `data/` – SQLite database saved locally

## Troubleshooting

### App does not start

Check:
- Node is installed
- dependencies are installed with `npm install`
- `.env` exists and has valid values

### Laptop agent does not connect

Check:
- `BASE_URL` points to the running web app
- `AGENT_API_KEY` matches the server value
- the web app is running and not failing startup

### No CAD output

This usually means FreeCAD is not installed. The app falls back to placeholder STL output. Install FreeCAD and rerun the worker to generate real models.

### No slicer output

Install PrusaSlicer or configure your real slicer path. Without it, the system generates a placeholder G-code file for testing.

## Summary

This project gives you the core workflow for:
- request capture
- local model generation
- user review/approval
- export and slicing
- print submission
- Azure deployment readiness

It is ready to extend into a true production AI-to-print system with the tooling and architecture already in place.
