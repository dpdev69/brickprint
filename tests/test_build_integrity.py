"""Regression cases for inventory, configuration and support-plate export."""
import csv
import json
from unittest import mock

import numpy as np
import pytest

from brickprint import cli, config, ldraw, pipeline, probe, settings, threemf, verify
from brickprint.project import read_project


@pytest.mark.parametrize("bad", ["1.9", "0.5", "-0.5", "NaN", "Infinity", "1.00000000000000001"])
def test_fractional_or_invalid_bom_is_rejected(tmp_path, bad):
    bom = tmp_path / "bom.csv"
    bom.write_text(f"part_num,quantity\n3005,2.0\n3024,{bad}\n")
    with pytest.raises(SystemExit, match="bom.csv:3: expected a whole quantity for 3024"):
        ldraw.read_bom(bom)


def test_explicit_filament_always_uses_its_own_colour():
    specs = ["porima-petg-white", "Blue=porima-petg-black"]
    cfg = config.load_config()
    for order in (specs, specs[::-1]):
        comp = settings.Composer(dict(cfg, filaments=order))
        explicit = comp.filament_for({"color_name": "Blue"}, keep_slot_colour=True)
        assert explicit == settings.load_profile("filament", "porima-petg-black")
        assert "colour" in explicit
        assert "colour" not in comp.filament_for({"color_name": "Red"}, keep_slot_colour=True)
        assert not comp.unused_specs()


def test_mesh_cache_tracks_library_dependencies_and_executable(tmp_path):
    library = tmp_path / "library"
    dep = library / "parts" / "s" / "stud.dat"
    dep.parent.mkdir(parents=True)
    dep.write_text("old")
    exe = tmp_path / "LDView"
    exe.write_text("first")
    cfg = dict(ldraw_dir=library, ldview=str(exe), cache_dir=tmp_path)
    first = ldraw.MeshCache(cfg).root
    assert ldraw.MeshCache(cfg).root == first
    dep.write_text("new geometry")
    second = ldraw.MeshCache(cfg).root
    assert second != first
    exe.write_text("upgraded")
    assert ldraw.MeshCache(cfg).root != second


def _mesh(width=8):
    return dict(V=np.array([[0, 0, 0], [width, 0, 0], [0, 8, 0], [0, 0, 4]], dtype=np.float32),
                T=np.array([[0, 1, 2], [0, 3, 1], [1, 3, 2], [0, 2, 3]]),
                size=np.array([width, 8, 4]), needs_support=False, rot="id")


def test_supports_preserve_compatible_groups_and_verify_the_export(tmp_path):
    cfg = dict(config.load_config(), support_set=["support_top_z_distance=0.24"])
    cfg["_composer"] = comp = settings.Composer(cfg)
    brim = {"brim_type": "outer_only", "brim_width": "3", "brim_object_gap": "0.2"}
    meshes = {"a.dat": dict(_mesh(), object_meta=brim), "b.dat": _mesh()}
    plates = [dict(color_id="1", color_name="Blue", rgb="0000FF", is_trans=False,
                   index=1, count=1, kind="supports ", support="plate", bbox=(55, 10),
                   items=[("a.dat", 5, 5, 8, 8), ("a.dat", 25, 5, 8, 8), ("b.dat", 45, 5, 8, 8)])]
    out = tmp_path / "supports.3mf"
    with mock.patch.object(comp, "compose", return_value={"enable_support": "0", "brim_type": "no_brim"}):
        threemf.write_project(cfg, {"set_num": "test", "name": "test"}, plates, meshes, out)
    expected = threemf.expected_support_settings(cfg, plates, meshes)
    assert threemf.validate_project(out, 180, 180, 180, expected)["bad_plates"] == 0
    proj = read_project(out)
    plate = proj["plates"][0]
    small, regular = plate["objects"]
    assert len(small["parts"]) == 2
    assert brim.items() <= small["meta"].items()
    assert "brim_type" not in regular["meta"]
    for obj in (small, regular):
        assert obj["meta"]["enable_support"] == "1"
        assert obj["meta"]["support_top_z_distance"] == "0.24"
    del small["meta"]["brim_type"]
    errors = threemf.object_setting_errors(plate, proj["settings"], expected)
    assert len(errors) == 1 and "brim_type" in errors[0]
    older_report = {"features": {"object_meta": {"a.dat": brim}}}
    recovered = verify._required_support_settings(proj, older_report)
    assert threemf.object_setting_errors(plate, proj["settings"], recovered) == errors


@pytest.mark.parametrize("oversize,issue", [(True, ""), (False, "timeout"), (True, "timeout"),
                                             (False, "empty layer"), (False, "verification"), (False, "")])
def test_strict_build_checks_exported_inventory_and_final_slice(tmp_path, monkeypatch, oversize, issue):
    library = tmp_path / "ldraw"
    (library / "parts").mkdir(parents=True)
    (library / "LDConfig.ldr").touch()
    meshes = {"3005.dat": _mesh(), "3024.dat": _mesh(250 if oversize else 8)}
    for name in meshes:
        (library / "parts" / name).touch()
    cfg = dict(config.load_config(preset="a1mini"), ldraw_dir=str(library),
               cache_dir=str(tmp_path / "cache"), profile="a1mini-pla-stock")
    monkeypatch.setattr(config, "load_config", lambda preset=None: cfg)
    monkeypatch.setenv("BRICKPRINT_NO_SWEEP", "1")
    stats = dict(used=True, parts=2, parts_verified=2, seconds=0)
    monkeypatch.setattr(pipeline, "_prepare_meshes", lambda *a, **kw: (meshes, stats, "bambu"))
    flagged = {"errors": {1: issue}} if issue == "timeout" else ({1: issue} if issue == "empty layer" else {})
    monkeypatch.setattr(probe, "plate_check", lambda *a: flagged.copy())
    monkeypatch.setattr(pipeline, "_run_verify", lambda *a: int(issue == "verification"))
    bom = tmp_path / "bom.csv"
    bom.write_text("part_num,quantity\n3005,1.0\n3024,3\n")
    rc = cli.main(["build", "--bom", str(bom), "--strict", "--verify", "--fit-test", "3005",
                   "--out", str(tmp_path / "result.3mf")])
    report = json.loads((tmp_path / "result_report.json").read_text())
    assert rc == int(bool(oversize or issue))
    assert report["verification_passed"] == (issue != "verification")
    assert report["requested_parts"] == report["mapped_parts"] == 4
    assert report["placed_parts"] == report["parts"] == (1 if oversize else 4)
    assert report["oversized_parts"] == (3 if oversize else 0)
    assert report["oversized_lots"] == int(oversize)
    assert report["floating_verified"] == (not issue and not oversize)
    with (tmp_path / "result_plates.csv").open() as f:
        fit = list(csv.DictReader(f))[-1]
    assert [float(fit[k]) for k in ("size_x_mm", "size_y_mm")] == [8, 8]
