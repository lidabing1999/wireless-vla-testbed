"""Regenerate the bundled siso20 profiles from the DICHASUS ARENA2036 scene.

Use sionna-rt==1.2.1. Pass the path to arena2036_complex.xml and an output
directory. The running RAN only needs the output files and Python's stdlib.
"""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from sionna.rt import PathSolver, PlanarArray, Receiver, Transmitter, load_scene_from_string

SCENE_COMMIT = "b7f53fd3d66a7b3a102b7c3dc6c89ca15c9c6a29"
CARRIER = 3_351_360_000
SAMPLE_RATE = 23_040_000
UE = [-2.0, -18.2345, 1.1]
GNB = [7.9555, -18.2345, 2.5025]  # DICHASUS roll-up-door array centre
PANEL_X = -0.5
PANEL_SIZE = [0.06, 0.9, 2.0]  # x thickness, y width, height, in metres
OFFSETS = np.linspace(-1.0, 1.0, 81)
FREQUENCIES = (np.arange(51 * 12) - 51 * 6) * 30_000.0
FIR_BASIS = np.exp(-2j * np.pi * FREQUENCIES[:, None] * np.arange(8) / SAMPLE_RATE)
FIR_FIT = np.linalg.pinv(FIR_BASIS)


def material(name):
    name = name.lower()
    if "window" in name or "glass" in name:
        return "glass"
    if "plasterboard" in name:
        return "plasterboard"
    if "wood" in name or "table" in name:
        return "wood"
    metals = ("container", "metal", "crane", "beam", "pillar", "framework", "shelf",
              "locker", "barrier", "roll-up", "roof", "mirror", "alumni", "paperwall")
    return "metal" if any(word in name for word in metals) else "concrete"


def load_factory(xml_path, panel):
    root = ET.parse(xml_path).getroot()
    for bsdf in root.findall("bsdf"):
        root.remove(bsdf)
    for kind in ("glass", "plasterboard", "wood", "metal", "concrete"):
        node = ET.Element("bsdf", type="itu-radio-material", id=f"mat-{kind}")
        ET.SubElement(node, "string", name="type", value=kind)
        root.insert(0, node)
    for shape in root.findall("shape"):
        shape.find("ref").set("id", "mat-" + material(shape.attrib["id"]))
        filename = shape.find("string[@name='filename']")
        filename.set("value", str((xml_path.parent / filename.attrib["value"]).resolve(strict=True)))
    if panel:
        shape = ET.SubElement(root, "shape", type="cube", id="mesh-crossing-panel")
        ET.SubElement(shape, "ref", id="mat-metal")
        transform = ET.SubElement(shape, "transform", name="to_world")
        ET.SubElement(transform, "scale", **dict(zip("xyz", (str(v / 2) for v in PANEL_SIZE))))
        ET.SubElement(transform, "translate", x=str(PANEL_X), y=str(UE[1]), z=str(PANEL_SIZE[2] / 2))
    scene = load_scene_from_string(ET.tostring(root, encoding="unicode"), merge_shapes=False)
    scene.frequency = CARRIER
    scene.tx_array = PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V")
    scene.rx_array = PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V")
    scene.add(Transmitter("ue", position=UE))
    scene.add(Receiver("gnb", position=GNB))
    return scene


def solve(scene, solver):
    paths = solver(scene, max_depth=3, samples_per_src=200_000, seed=41,
                   los=True, specular_reflection=True, refraction=False)
    coeff, delay = paths.cir(normalize_delays=False, out_type="numpy")
    coeff, delay = coeff.reshape(-1), delay.reshape(-1)
    valid = (delay >= 0) & (np.abs(coeff) > 0)
    if not np.any(valid):
        raise ValueError("no propagation paths at this position")
    direct = np.all(paths.interactions.numpy()[:, 0, 0, :] == 0, axis=0)
    a, tau = coeff[valid], delay[valid].astype(float)
    # Fit the complex response across the occupied NR band to the eight
    # causal taps the pinned VRTSIM publishes. Retain the absolute delays.
    response = np.exp(-2j * np.pi * FREQUENCIES[:, None] * tau) @ a
    taps = FIR_FIT @ response
    power = np.mean(np.abs(response) ** 2)
    nmse = np.mean(np.abs(FIR_BASIS @ taps - response) ** 2) / power
    weights = np.abs(a) ** 2
    spread = np.sqrt(np.average((tau - np.average(tau, weights=weights)) ** 2, weights=weights))
    return taps, (10 * np.log10(power), 10 * np.log10(max(nmse, 1e-30)), spread * 1e9,
                  bool(np.any(direct & valid)), int(valid.sum()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene_xml", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    solver = PathSolver()
    clear = solve(load_factory(args.scene_xml, False), solver)
    scene = load_factory(args.scene_xml, True)
    sweep = []
    for offset in OFFSETS:
        scene.get("crossing-panel").position = [PANEL_X, UE[1] + float(offset), PANEL_SIZE[2] / 2]
        sweep.append(solve(scene, solver))
    records = {"factory-clear": [clear], "factory-crossing": sweep + sweep[-2:0:-1]}
    if not clear[1][3] or all(r[1][3] for r in sweep) or not any(r[1][3] for r in sweep):
        raise ValueError("geometry did not produce the intended clear/obstructed direct path")
    # One digital reference for both profiles and all snapshots. Reserve
    # headroom for int16 convolution without removing the obstruction loss.
    largest_l1 = max(np.sum(np.abs(h)) for rows in records.values() for h, _ in rows)
    scale = 0.8 / largest_l1
    manifest = dict(source_commit=SCENE_COMMIT, scene_sha256=hashlib.sha256(args.scene_xml.read_bytes()).hexdigest(),
                    solver="Sionna RT " + version("sionna-rt"), max_depth=3, seed=41, samples_per_src=200_000,
                    carrier_hz=CARRIER, sample_rate_hz=SAMPLE_RATE, subcarrier_spacing_hz=30_000, prbs=51, taps=8,
                    ue_xyz_m=UE, gnb_xyz_m=GNB, panel_size_m=PANEL_SIZE, panel_x_m=PANEL_X,
                    panel_center_y_range_m=[UE[1] - 1, UE[1] + 1], panel_step_m=0.025,
                    digital_scale=float(scale), profiles={})
    args.output.mkdir(exist_ok=True, parents=True)
    for name, rows in records.items():
        payload = np.asarray([h * scale for h, _ in rows], dtype="<c8").tobytes()
        gain, error, spread, los, counts = np.asarray([metrics for _, metrics in rows]).T
        manifest["profiles"][name] = dict(snapshots=len(rows), sha256=hashlib.sha256(payload).hexdigest(),
            propagation_gain_db=[float(gain.min()), float(gain.max())], worst_fit_nmse_db=float(error.max()),
            rms_delay_spread_ns=float(np.median(spread)), los_snapshots=int(los.sum()),
            paths_per_snapshot=[int(counts.min()), int(counts.max())])
        (args.output / (name + ".cf32")).write_bytes(payload)
        print(name, manifest["profiles"][name], flush=True)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
