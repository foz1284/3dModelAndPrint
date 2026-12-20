#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests
from azure.storage.blob import BlobServiceClient
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / '.env')

import model_generator  # noqa: E402
from renderer import render_previews  # noqa: E402

BASE_URL = os.environ.get('BASE_URL', 'http://localhost:8080').rstrip('/')
AGENT_ID = os.environ.get('AGENT_ID', 'laptop-agent')
AGENT_KEY = os.environ.get('AGENT_API_KEY', 'dev-local-agent-key')
WORKSPACE = Path(os.environ.get('WORKSPACE', './workspace')).resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)

ARTIFACT_CONTENT_TYPES = {
    '.stl': 'model/stl',
    '.step': 'model/step',
    '.png': 'image/png',
    '.gcode': 'text/x-gcode',
    '.bgcode': 'application/octet-stream',
    '.py': 'text/x-python',
}


def log(message: str):
    print(f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {message}', flush=True)


def get_json(url: str):
    response = requests.get(url, headers={'x-agent-key': AGENT_KEY}, timeout=30)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def post_json(url: str, payload: dict):
    response = requests.post(url, headers={'x-agent-key': AGENT_KEY}, json=payload, timeout=120)
    if response.status_code >= 400:
        raise RuntimeError(f'{response.status_code}: {response.text}')
    return response.json()


def update_job(job_id: str, payload: dict):
    return post_json(f'{BASE_URL}/api/agent/jobs/{job_id}/update', {'agent': AGENT_ID, **payload})


def upload_artifact(job_id: str, file_path: Path, name: str | None = None) -> str:
    name = name or file_path.name
    content_type = ARTIFACT_CONTENT_TYPES.get(file_path.suffix.lower(), 'application/octet-stream')
    response = requests.post(
        f'{BASE_URL}/api/agent/jobs/{job_id}/artifacts/{name}',
        headers={'x-agent-key': AGENT_KEY, 'Content-Type': content_type},
        data=file_path.read_bytes(),
        timeout=300,
    )
    if response.status_code >= 400:
        raise RuntimeError(f'Artifact upload failed ({response.status_code}): {response.text}')
    return f'{response.json()["url"]}?v={int(time.time())}'


def job_dir(job_id: str) -> Path:
    path = WORKSPACE / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def current_dir(job_id: str) -> Path:
    path = job_dir(job_id) / 'current'
    path.mkdir(parents=True, exist_ok=True)
    return path


def should_require_approval(job: dict) -> bool:
    if 'requireApproval' in job:
        return bool(job.get('requireApproval'))
    return job.get('mode', 'approval') != 'one-shot'


def archive_to_blob(file_path: Path, blob_name: str):
    connection_string = os.environ.get('AZURE_STORAGE_CONNECTION_STRING')
    if not connection_string:
        return

    service = BlobServiceClient.from_connection_string(connection_string)
    container_client = service.get_container_client(os.environ.get('AZURE_STORAGE_CONTAINER', 'artifacts'))
    container_client.create_container(exist_ok=True)
    with open(file_path, 'rb') as handle:
        container_client.upload_blob(name=blob_name, data=handle, overwrite=True)


def find_freecad() -> str | None:
    configured = os.environ.get('FREECAD_CMD')
    if configured:
        return configured if Path(configured).exists() else shutil.which(configured)

    found = shutil.which('freecadcmd')
    if found:
        return found

    if sys.platform == 'win32':
        program_dirs = [os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')]
        candidates = []
        for base in filter(None, program_dirs):
            candidates.extend(Path(base).glob('FreeCAD*/bin/freecadcmd.exe'))
            candidates.extend(Path(base).glob('Programs/FreeCAD*/bin/freecadcmd.exe'))
        if candidates:
            return str(sorted(candidates)[-1])

    return None


def latest_revision(job: dict) -> str | None:
    revisions = job.get('revisions') or []
    if job.get('status') == 'needs_revision' and revisions:
        return revisions[-1].get('prompt')
    return None


def generate_model(job: dict) -> dict:
    """Build the model for a job and publish it to the job's `current` folder."""
    freecad = find_freecad()
    if not freecad:
        raise model_generator.GenerationError('FreeCAD not found. Install FreeCAD or set FREECAD_CMD.')

    out_dir = current_dir(job['id'])
    revision = latest_revision(job)
    previous_code_path = out_dir / 'model_code.py'
    previous_code = previous_code_path.read_text(encoding='utf-8') if previous_code_path.exists() else None
    prompt = job.get('prompt', '')
    if revision and not previous_code:
        prompt = f'{prompt}\n\nAdditional requirements: {revision}'
        revision = None

    version = len(job.get('revisions') or []) + 1
    result = model_generator.generate(
        prompt,
        job_dir(job['id']) / f'v{version}',
        freecad,
        log,
        revision=revision,
        previous_code=previous_code,
    )

    for stale in out_dir.glob('*'):
        if stale.is_file():
            stale.unlink()
    shutil.copy2(result.stl_path, out_dir / 'model.stl')
    if result.step_path and result.step_path.exists():
        shutil.copy2(result.step_path, out_dir / 'model.step')
    (out_dir / 'model_code.py').write_text(result.code, encoding='utf-8')

    size = result.report.get('size_mm')
    size_text = f' Size: {size[0]} x {size[1]} x {size[2]} mm.' if size else ''
    attempts_text = f' (attempt {result.attempts})' if result.attempts > 1 else ''
    return {'summary': f'{result.summary}{size_text}{attempts_text}', 'dir': out_dir}


def publish_model(job_id: str, out_dir: Path) -> dict:
    previews = render_previews(str(out_dir / 'model.stl'), out_dir)
    payload = {
        'modelUrl': upload_artifact(job_id, out_dir / 'model.stl'),
        'renderImages': [upload_artifact(job_id, path) for path in previews],
    }
    for extra in ('model.step', 'model_code.py'):
        if (out_dir / extra).exists():
            upload_artifact(job_id, out_dir / extra)
    return payload


def find_prusaslicer() -> str | None:
    configured = os.environ.get('PRUSASLICER_CMD')
    if configured:
        return configured if Path(configured).exists() else shutil.which(configured)

    found = shutil.which('prusa-slicer-console') or shutil.which('prusa-slicer') or shutil.which('prusaslicer')
    if found:
        return found

    if sys.platform == 'win32':
        for base in filter(None, [os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')]):
            candidates = sorted(Path(base).glob('Prusa3D/PrusaSlicer*/prusa-slicer-console.exe'))
            if candidates:
                return str(candidates[-1])

    return None


def slicer_profile_args() -> list[str]:
    args = []
    for option, variable in (
        ('--printer-profile', 'PRUSASLICER_PRINTER_PROFILE'),
        ('--print-profile', 'PRUSASLICER_PRINT_PROFILE'),
        ('--material-profile', 'PRUSASLICER_MATERIAL_PROFILE'),
    ):
        if os.environ.get(variable):
            args += [option, os.environ[variable]]
    if os.environ.get('PRUSASLICER_CONFIG'):
        args += ['--load', os.environ['PRUSASLICER_CONFIG']]
    return args


def export_gcode(job: dict, model_path: Path) -> Path:
    out_dir = job_dir(job['id'])
    for stale in ('output.gcode', 'output.bgcode'):
        (out_dir / stale).unlink(missing_ok=True)
    gcode_path = out_dir / 'output.gcode'

    slicer = find_prusaslicer()
    if not slicer:
        log('PrusaSlicer not found (set PRUSASLICER_CMD); writing placeholder G-code.')
        gcode_path.write_text('; placeholder gcode for local development\nG28\nG1 Z10\n', encoding='utf-8')
        return gcode_path

    profile_args = slicer_profile_args()
    if not profile_args:
        log('No PrusaSlicer printer profile configured; slicing with generic defaults, which may not suit your printer.')

    log(f'Running PrusaSlicer for {job["id"]}')
    try:
        result = subprocess.run(
            [slicer, *profile_args, '--export-gcode', str(model_path), '--output', str(gcode_path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=int(os.environ.get('PRUSASLICER_TIMEOUT_SECONDS', '600')),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('PrusaSlicer timed out.') from exc

    if result.returncode != 0 or not gcode_path.exists():
        output = '\n'.join(line for line in (result.stdout + result.stderr).splitlines() if 'incorrect keys' not in line)
        raise RuntimeError(f'PrusaSlicer failed (exit {result.returncode}): {output[-800:]}')

    # Profiles with binary_gcode enabled (MK4, XL, MINI...) write bgcode regardless of the
    # requested extension, and printers reject binary files named .gcode.
    with open(gcode_path, 'rb') as handle:
        is_binary = handle.read(4) == b'GCDE'
    if is_binary:
        gcode_path = gcode_path.rename(out_dir / 'output.bgcode')

    return gcode_path


def printer_file_name(job: dict, gcode_path: Path) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', job.get('prompt', '').lower()).strip('-')[:24].strip('-') or 'model'
    return f'{slug}-{job["id"][-6:]}-{time.strftime("%m%d%H%M%S")}{gcode_path.suffix}'


def submit_to_prusa_connect(job: dict, gcode_path: Path) -> dict:
    """Upload to Prusa Connect using the printer's API key (the legacy API PrusaSlicer's
    "PrusaConnect" physical printer uses). That API can upload and start a print but cannot
    report printer state, so progress has to be followed in Prusa Connect itself."""
    api_key = os.environ.get('PRUSA_CONNECT_API_KEY')
    if not api_key:
        return {'status': 'ready_to_print', 'summary': 'Sliced. No printer is configured (PRUSA_CONNECT_API_KEY); download the file to print it.'}

    connect_url = os.environ.get('PRUSA_CONNECT_URL', 'https://connect.prusa3d.com').rstrip('/')
    auto_start = os.environ.get('PRUSA_CONNECT_AUTO_START', 'true').lower() == 'true'
    file_name = printer_file_name(job, gcode_path)

    log(f'Uploading {file_name} to Prusa Connect (auto start: {auto_start})')
    with open(gcode_path, 'rb') as handle:
        response = requests.post(
            f'{connect_url}/api/files/local',
            headers={'X-Api-Key': api_key},
            files={'file': (file_name, handle, 'application/octet-stream')},
            data={'print': 'true' if auto_start else 'false', 'path': ''},
            timeout=600,
        )
    if response.status_code >= 400:
        raise RuntimeError(f'Prusa Connect upload failed ({response.status_code}): {response.text[:300]}')
    log(f'Prusa Connect accepted {file_name}: {response.status_code} {response.text[:200]}')

    if auto_start:
        return {
            'status': 'printing',
            'summary': f'Sent to the printer via Prusa Connect as {file_name} and started. Follow progress at {connect_url}.',
            'printJobId': file_name,
        }
    return {
        'status': 'uploaded',
        'summary': f'Uploaded to Prusa Connect as {file_name}. Start it from Prusa Connect or the printer.',
        'printJobId': file_name,
    }


def is_placeholder(job: dict, gcode_path: Path) -> str | None:
    code_path = current_dir(job['id']) / 'model_code.py'
    if not code_path.exists() or code_path.read_text(encoding='utf-8').startswith(model_generator.PLACEHOLDER_CODE.splitlines()[0]):
        return 'the model is a placeholder, not an AI-generated design'
    with open(gcode_path, 'rb') as handle:
        if handle.read(64).startswith(b'; placeholder gcode'):
            return 'the G-code is a placeholder because PrusaSlicer was not found'
    return None


def process_job(job: dict):
    update_job(job['id'], {'status': 'generating', 'summary': 'The laptop agent is designing the model.'})

    generated = generate_model(job)
    payload = publish_model(job['id'], generated['dir'])

    if should_require_approval(job):
        update_job(job['id'], {
            **payload,
            'status': 'awaiting_approval',
            'summary': generated['summary'],
            'requireApproval': True,
            'mode': 'approval',
        })
        return

    update_job(job['id'], {
        **payload,
        'status': 'approved',
        'summary': f'{generated["summary"]} One-shot mode: exporting immediately.',
        'requireApproval': False,
        'mode': 'one-shot',
        'approved': True,
    })
    complete_job(job)


def complete_job(job: dict):
    model_path = current_dir(job['id']) / 'model.stl'
    if not model_path.exists():
        log(f'No model found for {job["id"]}; generating one before export.')
        generated = generate_model(job)
        update_job(job['id'], publish_model(job['id'], generated['dir']))

    gcode_path = export_gcode(job, model_path)
    gcode_url = upload_artifact(job['id'], gcode_path)
    archive_to_blob(model_path, f'{job["id"]}/model.stl')
    archive_to_blob(gcode_path, f'{job["id"]}/{gcode_path.name}')

    placeholder_reason = is_placeholder(job, gcode_path)
    if placeholder_reason:
        log(f'Not sending {job["id"]} to the printer: {placeholder_reason}.')
        result = {'status': 'ready_to_print', 'summary': f'Sliced but not sent to the printer: {placeholder_reason}.'}
    else:
        result = submit_to_prusa_connect(job, gcode_path)

    update_job(job['id'], {**result, 'gcodeUrl': gcode_url})


def poll_for_work():
    return get_json(f'{BASE_URL}/api/agent/jobs/next?status=queued,needs_revision,approved,exporting')


def main():
    freecad = find_freecad()
    log(f'Agent {AGENT_ID} polling {BASE_URL}')
    log(f'FreeCAD: {freecad or "NOT FOUND"}')
    log(f'PrusaSlicer: {find_prusaslicer() or "NOT FOUND (placeholder G-code)"}'
        + (f' with printer profile "{os.environ["PRUSASLICER_PRINTER_PROFILE"]}"' if os.environ.get('PRUSASLICER_PRINTER_PROFILE') else ''))
    log(f'Azure OpenAI: {"configured" if model_generator.azure_openai_configured() else "not configured (placeholder models)"}')
    if os.environ.get('PRUSA_CONNECT_API_KEY'):
        auto_start = os.environ.get('PRUSA_CONNECT_AUTO_START', 'true').lower() == 'true'
        log(f'Printer: Prusa Connect, {"prints start automatically" if auto_start else "upload only"}')
    else:
        log('Printer: not configured (sliced files are only offered for download)')

    while True:
        job = None
        try:
            job = poll_for_work()
            if not job:
                time.sleep(5)
                continue

            log(f'Processing job {job["id"]} ({job.get("status")}): {job["prompt"]}')
            if job.get('status') in ('approved', 'exporting'):
                complete_job(job)
            else:
                process_job(job)

        except KeyboardInterrupt:
            log('Laptop agent stopped by user.')
            sys.exit(0)
        except Exception as exc:  # noqa: BLE001
            log(f'Job failed: {exc}')
            if job:
                try:
                    update_job(job['id'], {'status': 'failed', 'summary': f'Failed: {str(exc)[:600]}'})
                except Exception as update_exc:  # noqa: BLE001
                    log(f'Could not report failure: {update_exc}')
            time.sleep(10)


if __name__ == '__main__':
    main()
