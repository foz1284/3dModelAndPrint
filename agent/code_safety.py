"""Static checks for AI-generated FreeCAD model scripts.

Generated code is influenced by user prompts submitted through the web app, so it is treated
as untrusted. This check is one layer; freecad_harness.py also runs the code with restricted
builtins and a filtered Part module. Neither is a full sandbox.
"""
import ast

ALLOWED_IMPORTS = {'math', 'Part'}
ALLOWED_FREECAD_NAMES = {'Vector', 'Placement', 'Rotation', 'Matrix'}

BLOCKED_NAMES = {
    'eval', 'exec', 'compile', 'open', '__import__', 'globals', 'locals', 'vars', 'getattr',
    'setattr', 'delattr', 'input', 'breakpoint', 'exit', 'quit', 'help', 'memoryview', 'type',
    'object', 'super', 'classmethod', 'staticmethod', 'property', 'dir', 'id', 'hasattr',
    'FreeCAD', 'App', 'Gui', 'FreeCADGui', 'os', 'sys', 'subprocess', 'shutil', 'builtins',
}

BLOCKED_ATTRIBUTES = {
    'read', 'write', 'insert', 'export', 'open', 'save', 'load', 'importBrep', 'exportBrep',
    'exportStl', 'exportStep', 'exportIges', 'exportBinary', 'importBinary', 'importStep',
    'importIges', 'exportBrepToString', 'importBrepFromString', 'dumpToString', 'ParamGet',
    'loadFile', 'newDocument', 'openDocument', 'format', 'format_map',
}


def check_model_code(code: str) -> list[str]:
    """Return a list of problems; an empty list means the code passed."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f'Syntax error on line {exc.lineno}: {exc.msg}']

    problems = []
    for node in ast.walk(tree):
        line = getattr(node, 'lineno', '?')

        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS:
                    problems.append(f'Line {line}: import of "{alias.name}" is not allowed.')
        elif isinstance(node, ast.ImportFrom):
            if node.module == 'FreeCAD':
                bad = [alias.name for alias in node.names if alias.name not in ALLOWED_FREECAD_NAMES]
                if bad:
                    problems.append(f'Line {line}: only Vector, Placement, Rotation, Matrix may be imported from FreeCAD.')
            elif node.module not in ALLOWED_IMPORTS:
                problems.append(f'Line {line}: import from "{node.module}" is not allowed.')
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith('_'):
                problems.append(f'Line {line}: access to private attribute "{node.attr}" is not allowed.')
            elif node.attr in BLOCKED_ATTRIBUTES:
                problems.append(f'Line {line}: ".{node.attr}" is not allowed (no file or document access).')
        elif isinstance(node, ast.Name):
            if node.id.startswith('__') or node.id in BLOCKED_NAMES:
                problems.append(f'Line {line}: use of "{node.id}" is not allowed.')
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            problems.append(f'Line {line}: {type(node).__name__} is not allowed in model scripts.')

    if not any(isinstance(n, ast.Name) and n.id == 'result' and isinstance(n.ctx, ast.Store) for n in ast.walk(tree)):
        problems.append('The script never assigns `result`. Assign the final solid to `result`.')

    return problems
