"""Offline acceptance of deterministic, bidirectional surface screening."""

from pathlib import Path
import tempfile
import unittest

import trimesh

from cad_verification import (
    MeshLoadError,
    VerificationConfigError,
    VerificationFailure,
    compare_mesh_surfaces,
)


class SurfaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source.stl"
        self.candidate = self.root / "candidate.stl"
        self.mesh = trimesh.creation.box(extents=(10, 20, 30))
        self.mesh.export(self.source)
        self.options = dict(tolerance_mm=0.05, area_samples=128,
                            centroid_samples=64, seed=20261129, batch_size=16)

    def test_identical_and_deterministic(self):
        self.mesh.export(self.candidate)
        first = compare_mesh_surfaces(self.source, self.candidate, **self.options)
        second = compare_mesh_surfaces(self.source, self.candidate, **self.options)
        self.assertEqual(first, second)
        self.assertEqual(first["status"], "pass")
        for key in ("source_to_candidate", "candidate_to_source"):
            self.assertLess(first[key]["max_mm"], 1e-8)
            self.assertEqual(first[key]["samples"], 140)
            self.assertEqual(first[key]["over_tolerance"], 0)

    def test_translation_is_not_aligned_away(self):
        self.mesh.apply_translation((1, 0, 0))
        self.mesh.export(self.candidate)
        with self.assertRaises(VerificationFailure) as caught:
            compare_mesh_surfaces(self.source, self.candidate, **self.options)
        evidence = caught.exception.evidence
        self.assertEqual(evidence["status"], "different")
        self.assertGreater(evidence["source_to_candidate"]["max_mm"], 0.9)
        self.assertGreater(evidence["candidate_to_source"]["max_mm"], 0.9)

    def test_added_local_geometry_requires_reverse_direction(self):
        extra = trimesh.creation.box(extents=(1, 1, 1))
        extra.apply_translation((0, 0, 20))
        trimesh.util.concatenate((self.mesh, extra)).export(self.candidate)
        with self.assertRaises(VerificationFailure) as caught:
            compare_mesh_surfaces(self.source, self.candidate, **self.options)
        evidence = caught.exception.evidence
        self.assertLess(evidence["source_to_candidate"]["max_mm"], 1e-8)
        self.assertGreater(evidence["candidate_to_source"]["max_mm"], 4)

    def test_missing_empty_and_invalid_files(self):
        for data in (None, b"", b"not an STL"):
            with self.subTest(data=data):
                if data is not None:
                    self.candidate.write_bytes(data)
                with self.assertRaises(MeshLoadError):
                    compare_mesh_surfaces(self.source, self.candidate, **self.options)

    def test_invalid_configuration(self):
        for name, value in (("tolerance_mm", float("nan")), ("tolerance_mm", 0),
                            ("area_samples", True), ("centroid_samples", 0),
                            ("seed", -1), ("batch_size", 257)):
            with self.subTest(name=name, value=value):
                with self.assertRaises(VerificationConfigError):
                    compare_mesh_surfaces(self.source, self.candidate,
                                          **{**self.options, name: value})
