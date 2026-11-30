"""Deterministic sampled comparison of two exported STL surfaces."""

from pathlib import Path
import math
from numbers import Real

import numpy as np
import trimesh

from .errors import MeshLoadError, VerificationConfigError, VerificationFailure


def compare_mesh_surfaces(
    source_path: Path,
    candidate_path: Path,
    *,
    tolerance_mm: float,
    area_samples: int,
    centroid_samples: int,
    seed: int,
    batch_size: int,
) -> dict:
    """Compare surfaces in both directions in unchanged world coordinates.

    A pass establishes sampled proximity only, not exact BREP equivalence.
    A mismatch raises VerificationFailure with both directions of evidence.
    """
    if (isinstance(tolerance_mm, bool) or not isinstance(tolerance_mm, Real)
            or not math.isfinite(tolerance_mm) or tolerance_mm <= 0):
        raise VerificationConfigError("tolerance_mm must be finite and positive")
    for name, value, low, high in (
        ("area_samples", area_samples, 1, 100000),
        ("centroid_samples", centroid_samples, 1, 100000),
        ("seed", seed, 0, 2**64 - 1),
        ("batch_size", batch_size, 1, 256),
    ):
        if type(value) is not int or not low <= value <= high:
            raise VerificationConfigError(f"{name} must be an integer in [{low}, {high}]")
    source = _load(source_path)
    candidate = _load(candidate_path)
    try:
        forward = _directed(source, candidate, tolerance_mm, area_samples,
                            centroid_samples, seed, batch_size)
        reverse = _directed(candidate, source, tolerance_mm, area_samples,
                            centroid_samples, seed, batch_size)
        result = {
            "schema": "surface-comparison/1",
            "method": "bidirectional sampled point-to-triangle distance, fixed world coordinates",
            "tolerance_mm": float(tolerance_mm),
            "area_samples": area_samples,
            "max_centroid_samples": centroid_samples,
            "seed": seed,
            "batch_size": batch_size,
            "source": _info(source),
            "candidate": _info(candidate),
            "source_to_candidate": forward,
            "candidate_to_source": reverse,
            "status": "pass" if max(forward["max_mm"], reverse["max_mm"]) <= tolerance_mm else "different",
            "limitations": [
                "Finite sampling of tessellated surfaces, not exact BREP equivalence.",
                "Mesh topology is separate evidence, not a sampled-distance acceptance criterion.",
            ],
        }
    except Exception as exc:
        raise MeshLoadError(f"Could not measure mesh surfaces: {exc}") from exc
    if result["status"] != "pass":
        raise VerificationFailure("sampled surface distance exceeds tolerance", evidence=result)
    return result


def _load(path):
    path = Path(path)
    try:
        if path.suffix.lower() != ".stl" or not path.is_file() or not path.stat().st_size:
            raise ValueError("expected a nonempty STL file")
        mesh = trimesh.load(str(path), force="mesh", process=False)
        if (not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces)
                or not np.isfinite(mesh.vertices).all()):
            raise ValueError("invalid or empty triangle geometry")
        mesh.merge_vertices(digits_vertex=12)
        areas = np.asarray(mesh.area_faces)
        if not np.isfinite(areas).all() or not math.isfinite(areas.sum()) or areas.sum() <= 0:
            raise ValueError("invalid triangle areas")
        return mesh
    except Exception as exc:
        raise MeshLoadError(f"Could not load STL {path}: {exc}") from exc


def _sample(mesh, area_samples, centroid_samples, seed):
    areas = np.asarray(mesh.area_faces)
    rng = np.random.default_rng(seed)
    ids = rng.choice(len(areas), size=area_samples, p=areas / areas.sum())
    triangles = mesh.triangles[ids]
    uv = rng.random((area_samples, 2))
    outside = uv.sum(axis=1) > 1
    uv[outside] = 1 - uv[outside]
    points = (triangles[:, 0]
              + uv[:, 0, None] * (triangles[:, 1] - triangles[:, 0])
              + uv[:, 1, None] * (triangles[:, 2] - triangles[:, 0]))
    ids = np.linspace(0, len(areas) - 1, min(len(areas), centroid_samples), dtype=int)
    return np.concatenate([points, mesh.triangles_center[ids]])


def _directed(source, target, tolerance, area_samples, centroid_samples, seed, batch_size):
    points = _sample(source, area_samples, centroid_samples, seed)
    distances = []
    for start in range(0, len(points), batch_size):
        _, batch, _ = trimesh.proximity.closest_point(target, points[start:start + batch_size])
        distances.extend(batch)
    values = np.asarray(distances)
    if len(values) != len(points) or not np.isfinite(values).all():
        raise ValueError("nonfinite or incomplete surface distances")
    index = int(np.argmax(values))
    return {
        "samples": len(values),
        "max_mm": float(values[index]),
        "p95_mm": float(np.quantile(values, .95)),
        "rms_mm": float(np.sqrt(np.mean(values * values))),
        "worst_point_mm": points[index].tolist(),
        "over_tolerance": int(np.count_nonzero(values > tolerance)),
    }


def _info(mesh):
    volume = float(mesh.volume)
    if not math.isfinite(volume):
        raise ValueError("nonfinite mesh volume")
    return {
        "triangles": len(mesh.faces),
        "watertight": bool(mesh.is_watertight),
        "bounds_mm": mesh.bounds.tolist(),
        "mesh_volume_mm3": volume,
    }
