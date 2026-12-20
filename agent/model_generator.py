"""Turns a text prompt into a validated STL/STEP using Azure OpenAI and FreeCAD."""
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import requests

from code_safety import check_model_code

HARNESS_PATH = Path(__file__).with_name('freecad_harness.py')
PLACEHOLDER_CODE = '# Summary: Placeholder block (Azure OpenAI is not configured).\nresult = box(50, 50, 12)\n'

SYSTEM_PROMPT = """You are a CAD engineer writing FreeCAD Python scripts that produce parts for FDM 3D printing.

Reply with ONE ```python code block and nothing else. The first line of the script must be a comment
of the form `# Summary: <one sentence describing the design and its key dimensions>`.

The script runs in a restricted environment. Rules:
- Units are millimetres. Assign the final solid to a variable named `result`.
- Only `import math`, `import Part` and `from FreeCAD import Vector, Placement, Rotation, Matrix` are allowed.
- No file access, no other imports, no classes, no names or attributes starting with an underscore,
  no getattr/eval/exec/open/str.format.
- Prefer these pre-loaded helpers (all positions are (x, y, z) tuples or Vectors):
    box(length, width, height, at=(0,0,0))              # corner at `at`
    cylinder(radius, height, at=(0,0,0), axis=(0,0,1))  # base centre at `at`
    cone(radius1, radius2, height, at=(0,0,0), axis=(0,0,1))
    sphere(radius, at=(0,0,0))
    torus(major_radius, minor_radius, at=(0,0,0), axis=(0,0,1))
    extrude_polygon([(x, y), ...], height, z=0)          # closed 2D outline extruded along +Z
    revolve_polygon([(r, z), ...], angle=360)            # outline in the XZ plane revolved about Z
    union(a, b, ...), cut(base, tool, ...), intersect(a, b)
    translate(shape, (dx, dy, dz)), rotate(shape, degrees, axis=(0,0,1), center=(0,0,0)),
    mirror(shape, normal=(1,0,0), base=(0,0,0))
    fillet(shape, radius, edges=None), chamfer(shape, size, edges=None)  # edges=None means all edges
    edges_where(shape, lambda e: <condition>)            # select edges, e.g. by e.BoundBox.ZMin
    shell(shape, thickness, [faces_to_remove]), top_face(shape)
  The `Part` module (makeBox, makeCylinder, makePolygon, Face, Wire, LineSegment, Circle, ...) and
  shape methods (.fuse, .cut, .common, .extrude, .revolve, .makeFillet, .Edges, .Faces, .BoundBox) are
  also available.

Design for printing:
- One watertight solid, lying flat on a large base face at Z=0, with no unsupported overhangs steeper
  than 45 degrees where possible.
- Walls at least 1.6 mm thick; add 0.2-0.3 mm clearance to holes and fits; screw holes sized for the
  stated screw.
- Small fillets (0.5-2 mm) on outer edges improve strength and appearance, but apply them before
  complex booleans or only to selected edges; filleting every edge of a complex shape often fails.
- Keep the part within {bed_x} x {bed_y} x {bed_z} mm.
- If the request is vague, choose sensible real-world dimensions and state them in the Summary.
"""


@dataclass
class GenerationResult:
    stl_path: Path
    step_path: Path | None
    code: str
    summary: str
    attempts: int
    report: dict = field(default_factory=dict)
    used_ai: bool = True


class GenerationError(RuntimeError):
    pass


def azure_openai_configured() -> bool:
    return all(os.environ.get(name) for name in ('AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_API_KEY', 'AZURE_OPENAI_DEPLOYMENT'))


def bed_size() -> list[float]:
    return [float(os.environ.get(name, default)) for name, default in (
        ('PRINTER_BED_X', '250'), ('PRINTER_BED_Y', '210'), ('PRINTER_BED_Z', '220'))]


def call_azure_openai(messages: list[dict]) -> str:
    endpoint = os.environ['AZURE_OPENAI_ENDPOINT'].split('?')[0].split('/openai')[0].rstrip('/')
    deployment = os.environ['AZURE_OPENAI_DEPLOYMENT']
    api_version = os.environ.get('AZURE_OPENAI_API_VERSION', '2024-10-21')
    response = requests.post(
        f'{endpoint}/openai/deployments/{deployment}/chat/completions',
        params={'api-version': api_version},
        headers={'api-key': os.environ['AZURE_OPENAI_API_KEY']},
        json={'messages': messages},
        timeout=int(os.environ.get('AZURE_OPENAI_TIMEOUT_SECONDS', '240')),
    )
    if response.status_code >= 400:
        raise GenerationError(f'Azure OpenAI returned {response.status_code}: {response.text[:500]}')
    return response.json()['choices'][0]['message']['content'] or ''


def extract_code(reply: str) -> str:
    match = re.search(r'```(?:python|py)?\s*\n(.*?)```', reply, re.DOTALL)
    return (match.group(1) if match else reply).strip() + '\n'


def extract_summary(code: str) -> str:
    match = re.search(r'^#\s*Summary:\s*(.+)$', code, re.MULTILINE)
    return match.group(1).strip()[:400] if match else 'Model generated.'


def run_harness(freecad: str, code: str, work_dir: Path, attempt: int, timeout: int) -> dict:
    attempt_dir = work_dir / f'attempt-{attempt}'
    attempt_dir.mkdir(parents=True, exist_ok=True)
    code_path = attempt_dir / 'model_code.py'
    code_path.write_text(code, encoding='utf-8')
    config = {
        'code_path': str(code_path),
        'stl_path': str(attempt_dir / 'model.stl'),
        'step_path': str(attempt_dir / 'model.step'),
        'report_path': str(attempt_dir / 'report.json'),
        'bed_size': bed_size(),
    }
    config_path = attempt_dir / 'harness.json'
    config_path.write_text(json.dumps(config), encoding='utf-8')

    try:
        completed = subprocess.run(
            [freecad, str(HARNESS_PATH)],
            env={**os.environ, 'HARNESS_CONFIG': str(config_path)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        output = (completed.stdout + completed.stderr)[-1500:]
    except subprocess.TimeoutExpired:
        return {'ok': False, 'errors': [f'FreeCAD timed out after {timeout}s. Simplify the geometry.'], 'dir': attempt_dir}

    report_path = Path(config['report_path'])
    if not report_path.exists():
        return {'ok': False, 'errors': [f'FreeCAD produced no report. Output:\n{output}'], 'dir': attempt_dir}

    report = json.loads(report_path.read_text(encoding='utf-8'))
    report['dir'] = attempt_dir
    return report


def build_messages(prompt: str, revision: str | None, previous_code: str | None) -> list[dict]:
    bed_x, bed_y, bed_z = bed_size()
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT.format(bed_x=bed_x, bed_y=bed_y, bed_z=bed_z)}]
    if revision and previous_code:
        messages.append({'role': 'user', 'content': f'Original request:\n{prompt}'})
        messages.append({'role': 'assistant', 'content': f'```python\n{previous_code}```'})
        messages.append({'role': 'user', 'content': f'Revise the design. Change request:\n{revision}\n\nKeep everything else the same.'})
    else:
        messages.append({'role': 'user', 'content': f'Design this part:\n{prompt}'})
    return messages


def generate(
    prompt: str,
    work_dir: Path,
    freecad: str,
    log,
    revision: str | None = None,
    previous_code: str | None = None,
) -> GenerationResult:
    timeout = int(os.environ.get('FREECAD_TIMEOUT_SECONDS', '300'))
    max_attempts = max(1, int(os.environ.get('MODEL_MAX_ATTEMPTS', '3')))
    work_dir.mkdir(parents=True, exist_ok=True)

    if not azure_openai_configured():
        log('Azure OpenAI is not configured; generating the placeholder block.')
        report = run_harness(freecad, PLACEHOLDER_CODE, work_dir, 0, timeout)
        if not report.get('ok'):
            raise GenerationError('Placeholder model failed: ' + '; '.join(report.get('errors', [])))
        return GenerationResult(
            stl_path=report['dir'] / 'model.stl', step_path=report['dir'] / 'model.step',
            code=PLACEHOLDER_CODE, summary=extract_summary(PLACEHOLDER_CODE), attempts=0,
            report=report, used_ai=False,
        )

    messages = build_messages(prompt, revision, previous_code)
    last_errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        log(f'Asking Azure OpenAI for a model script (attempt {attempt}/{max_attempts}).')
        reply = call_azure_openai(messages)
        code = extract_code(reply)

        errors = check_model_code(code)
        if errors:
            log(f'Generated script failed the safety check: {errors}')
            (work_dir / f'attempt-{attempt}-rejected.py').write_text(code, encoding='utf-8')
            report = {'ok': False, 'errors': errors}
        else:
            report = run_harness(freecad, code, work_dir, attempt, timeout)

        if report.get('ok'):
            for warning in report.get('warnings', []):
                log(f'Warning: {warning}')
            return GenerationResult(
                stl_path=report['dir'] / 'model.stl', step_path=report['dir'] / 'model.step',
                code=code, summary=extract_summary(code), attempts=attempt, report=report,
            )

        last_errors = report.get('errors', [])
        log(f'Attempt {attempt} failed: {last_errors}')
        messages.append({'role': 'assistant', 'content': f'```python\n{code}```'})
        messages.append({
            'role': 'user',
            'content': 'That script failed:\n' + '\n'.join(last_errors) + '\n\nFix it and reply with the complete corrected script.',
        })

    raise GenerationError(f'No valid model after {max_attempts} attempts. Last errors: ' + ' | '.join(last_errors))
