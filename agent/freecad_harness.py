# Runs inside freecadcmd. Executes a generated model script with a restricted namespace,
# validates the resulting solid, exports STL/STEP and writes a JSON report.
# Configuration comes from the JSON file named by the HARNESS_CONFIG environment variable,
# because freecadcmd does not forward command-line arguments to scripts.
import builtins
import json
import math
import os
import traceback
import types

CONFIG = json.loads(open(os.environ['HARNESS_CONFIG'], encoding='utf-8').read())
report = {'ok': False, 'errors': [], 'warnings': []}


def write_report():
    with open(CONFIG['report_path'], 'w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2)


BLOCKED_PART_NAMES = {'read', 'insert', 'export', 'open', 'show'}


def build_part_proxy(part_module):
    proxy = types.SimpleNamespace()
    for name in dir(part_module):
        if name.startswith('_') or name in BLOCKED_PART_NAMES:
            continue
        value = getattr(part_module, name)
        if isinstance(value, types.ModuleType):
            continue
        setattr(proxy, name, value)
    return proxy


SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in (
        'abs', 'all', 'any', 'bool', 'dict', 'enumerate', 'filter', 'float', 'int', 'isinstance',
        'len', 'list', 'map', 'max', 'min', 'pow', 'print', 'range', 'reversed', 'round', 'set',
        'sorted', 'str', 'sum', 'tuple', 'zip', 'ValueError', 'Exception',
    )
}


try:
    import FreeCAD
    import MeshPart
    import Part
    from FreeCAD import Matrix, Placement, Rotation, Vector

    part_proxy = build_part_proxy(Part)
    allowed_modules = {'math': math, 'Part': part_proxy}

    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == 'FreeCAD':
            allowed = {'Vector': Vector, 'Placement': Placement, 'Rotation': Rotation, 'Matrix': Matrix}
            if not fromlist or any(item not in allowed for item in fromlist):
                raise ImportError('Only "from FreeCAD import Vector, Placement, Rotation, Matrix" is allowed.')
            return types.SimpleNamespace(**allowed)
        if name in allowed_modules:
            return allowed_modules[name]
        raise ImportError(f'Import of "{name}" is not allowed in model scripts.')

    SAFE_BUILTINS['__import__'] = restricted_import

    def vec(point):
        return point if isinstance(point, Vector) else Vector(*point)

    def box(length, width, height, at=(0, 0, 0)):
        return Part.makeBox(length, width, height, vec(at))

    def cylinder(radius, height, at=(0, 0, 0), axis=(0, 0, 1)):
        return Part.makeCylinder(radius, height, vec(at), vec(axis))

    def cone(radius1, radius2, height, at=(0, 0, 0), axis=(0, 0, 1)):
        return Part.makeCone(radius1, radius2, height, vec(at), vec(axis))

    def sphere(radius, at=(0, 0, 0)):
        return Part.makeSphere(radius, vec(at))

    def torus(major_radius, minor_radius, at=(0, 0, 0), axis=(0, 0, 1)):
        return Part.makeTorus(major_radius, minor_radius, vec(at), vec(axis))

    def polygon_face(points):
        pts = [vec((p[0], p[1], p[2] if len(p) > 2 else 0)) for p in points]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        return Part.Face(Part.makePolygon(pts))

    def extrude_polygon(points, height, z=0):
        face = polygon_face(points)
        face.translate(Vector(0, 0, z))
        return face.extrude(Vector(0, 0, height))

    def revolve_polygon(points_xz, angle=360):
        pts = [vec((p[0], 0, p[1])) for p in points_xz]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        face = Part.Face(Part.makePolygon(pts))
        return face.revolve(Vector(0, 0, 0), Vector(0, 0, 1), angle)

    def union(*shapes):
        result = shapes[0]
        for shape in shapes[1:]:
            result = result.fuse(shape)
        return result.removeSplitter()

    def cut(base, *tools):
        result = base
        for tool in tools:
            result = result.cut(tool)
        return result.removeSplitter()

    def intersect(a, b):
        return a.common(b).removeSplitter()

    def translate(shape, offset):
        moved = shape.copy()
        moved.translate(vec(offset))
        return moved

    def rotate(shape, angle_degrees, axis=(0, 0, 1), center=(0, 0, 0)):
        turned = shape.copy()
        turned.rotate(vec(center), vec(axis), angle_degrees)
        return turned

    def mirror(shape, normal=(1, 0, 0), base=(0, 0, 0)):
        return shape.mirror(vec(base), vec(normal))

    def fillet(shape, radius, edges=None):
        return shape.makeFillet(radius, edges if edges is not None else shape.Edges)

    def chamfer(shape, size, edges=None):
        return shape.makeChamfer(size, edges if edges is not None else shape.Edges)

    def shell(shape, thickness, faces_to_remove):
        return shape.makeThickness(faces_to_remove, -abs(thickness), 1e-3)

    def edges_where(shape, predicate):
        return [edge for edge in shape.Edges if predicate(edge)]

    def top_face(shape):
        return max(shape.Faces, key=lambda face: face.CenterOfMass.z)

    toolkit = {
        'math': math, 'Part': part_proxy, 'Vector': Vector, 'Placement': Placement,
        'Rotation': Rotation, 'Matrix': Matrix, 'box': box, 'cylinder': cylinder, 'cone': cone,
        'sphere': sphere, 'torus': torus, 'polygon_face': polygon_face,
        'extrude_polygon': extrude_polygon, 'revolve_polygon': revolve_polygon, 'union': union,
        'cut': cut, 'intersect': intersect, 'translate': translate, 'rotate': rotate,
        'mirror': mirror, 'fillet': fillet, 'chamfer': chamfer, 'shell': shell,
        'edges_where': edges_where, 'top_face': top_face,
    }

    namespace = {'__builtins__': SAFE_BUILTINS, '__name__': 'model_code', **toolkit}
    code = open(CONFIG['code_path'], encoding='utf-8').read()

    try:
        exec(compile(code, 'model_code.py', 'exec'), namespace)
    except Exception:  # noqa: BLE001
        details = traceback.format_exc(limit=4)
        report['errors'].append('The script raised an exception:\n' + details)
        if 'NotDone' in details or 'OCCError' in details:
            report['errors'].append(
                'Hint: a geometry operation failed. Fillets/chamfers that are too large for the adjacent '
                'faces are the usual cause; use a smaller radius, select fewer edges with edges_where(), '
                'or fillet simple shapes before combining them.'
            )
        raise SystemExit

    result = namespace.get('result')
    if not isinstance(result, Part.Shape):
        report['errors'].append('The script must assign the final solid to a variable named `result` (a Part.Shape).')
        raise SystemExit

    solids = result.Solids
    if not solids:
        report['errors'].append('`result` contains no solids. Build closed solids (boxes, extrusions, revolutions), not faces or wires.')
        raise SystemExit

    if not result.isValid():
        fixed = result.copy()
        fixed.fix(1e-4, 1e-4, 1e-3)
        if fixed.isValid():
            result = fixed
            report['warnings'].append('Shape had minor geometry errors that were auto-fixed.')
        else:
            report['errors'].append('`result` is not a valid solid (self-intersecting or broken geometry). Simplify the boolean operations.')

    open_solids = [index for index, solid in enumerate(solids) if not solid.isClosed()]
    if open_solids:
        report['errors'].append(f'Solids {open_solids} are not closed (not watertight).')

    if result.Volume < 1.0:
        report['errors'].append(f'Volume is only {result.Volume:.3f} mm^3; the model is empty or degenerate.')

    if len(solids) > 1:
        report['warnings'].append(f'Model consists of {len(solids)} separate solids; they will print as separate pieces.')

    bb = result.BoundBox
    result.translate(Vector(-(bb.XMin + bb.XMax) / 2, -(bb.YMin + bb.YMax) / 2, -bb.ZMin))
    bb = result.BoundBox
    size = [round(bb.XLength, 2), round(bb.YLength, 2), round(bb.ZLength, 2)]
    bed = CONFIG['bed_size']
    fits = all(size[i] <= bed[i] for i in range(3)) or (
        size[1] <= bed[0] and size[0] <= bed[1] and size[2] <= bed[2]
    )
    if not fits:
        report['errors'].append(f'Model size {size} mm does not fit the printer build volume {bed} mm.')

    report['size_mm'] = size
    report['volume_mm3'] = round(result.Volume, 2)
    report['solid_count'] = len(solids)

    if report['errors']:
        raise SystemExit

    mesh = MeshPart.meshFromShape(Shape=result, LinearDeflection=0.05, AngularDeflection=0.2618)
    mesh.write(CONFIG['stl_path'])
    result.exportStep(CONFIG['step_path'])
    report['facets'] = mesh.CountFacets
    report['ok'] = True
except SystemExit:
    pass
except Exception:  # noqa: BLE001
    report['errors'].append('Harness failure:\n' + traceback.format_exc(limit=4))
finally:
    write_report()
