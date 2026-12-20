"""Static PNG previews of an STL file using matplotlib (no GPU or display needed)."""
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402

VIEWS = {
    'iso': (25, -55),
    'front': (0, -90),
    'top': (90, -90),
}
MAX_RENDER_TRIANGLES = 60000


def load_stl(path: str) -> np.ndarray:
    """Return triangles as an (n, 3, 3) array. Handles binary and ASCII STL."""
    data = Path(path).read_bytes()
    if len(data) >= 84:
        count = int.from_bytes(data[80:84], 'little')
        if len(data) == 84 + count * 50:
            record = np.dtype([('normal', '<f4', 3), ('vertices', '<f4', (3, 3)), ('attr', '<u2')])
            return np.frombuffer(data, dtype=record, count=count, offset=84)['vertices'].astype(float)

    vertices = [
        [float(value) for value in line.split()[1:4]]
        for line in data.decode('utf-8', errors='ignore').splitlines()
        if line.strip().startswith('vertex')
    ]
    return np.array(vertices, dtype=float).reshape(-1, 3, 3)


def render_previews(stl_path: str, output_dir: Path) -> list[Path]:
    triangles = load_stl(stl_path)
    if len(triangles) == 0:
        return []
    if len(triangles) > MAX_RENDER_TRIANGLES:
        step = int(np.ceil(len(triangles) / MAX_RENDER_TRIANGLES))
        triangles = triangles[::step]

    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.where(lengths == 0, 1, lengths)

    mins = triangles.reshape(-1, 3).min(axis=0)
    maxs = triangles.reshape(-1, 3).max(axis=0)
    center = (mins + maxs) / 2
    half = max((maxs - mins).max() / 2, 1e-6)
    size_label = ' x '.join(f'{value:.1f}' for value in (maxs - mins)) + ' mm'

    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for name, (elevation, azimuth) in VIEWS.items():
        elev_rad, azim_rad = np.radians(elevation), np.radians(azimuth)
        view_dir = np.array([np.cos(elev_rad) * np.cos(azim_rad), np.cos(elev_rad) * np.sin(azim_rad), np.sin(elev_rad)])
        light = view_dir + np.array([0.3, 0.2, 0.6])
        light = light / np.linalg.norm(light)
        intensity = np.clip(np.abs(normals @ light), 0, 1) * 0.75 + 0.25
        base = np.array([0.22, 0.74, 0.97])
        colors = np.clip(intensity[:, None] * base, 0, 1)

        figure = plt.figure(figsize=(8, 6), dpi=100, facecolor='#0f172a')
        axes = figure.add_subplot(111, projection='3d', facecolor='#0f172a')
        axes.add_collection3d(Poly3DCollection(
            triangles, facecolors=colors, edgecolors=colors, linewidths=0.3, antialiased=False))
        axes.set_xlim(center[0] - half, center[0] + half)
        axes.set_ylim(center[1] - half, center[1] + half)
        axes.set_zlim(center[2] - half, center[2] + half)
        axes.set_box_aspect((1, 1, 1))
        axes.view_init(elev=elevation, azim=azimuth)
        axes.set_axis_off()
        figure.text(0.03, 0.95, f'{name} view', color='#7dd3fc', fontsize=12)
        figure.text(0.03, 0.03, size_label, color='#cbd5e1', fontsize=11)
        figure.subplots_adjust(0, 0, 1, 1)

        path = output_dir / f'preview-{name}.png'
        figure.savefig(path, facecolor=figure.get_facecolor())
        plt.close(figure)
        outputs.append(path)

    return outputs
