"""Generate the matched factory profile with Sionna PHY 2.2.0 on CPU."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path

import numpy as np
from sionna.phy import config
from sionna.phy.channel.tr38901 import Antenna, InF
import torch


def realization(reference, offset, seed):
    # Reset the same stochastic drop at each screen position. Only the screen moves.
    config.seed = seed
    carrier = reference["carrier_hz"]
    antenna = Antenna(polarization="single", polarization_type="V", antenna_pattern="omni",
                      carrier_frequency=carrier, device="cpu")
    ue, bs = (torch.tensor([[reference[key]]]) for key in ("ue_xyz_m", "gnb_xyz_m"))
    _, width, height = reference["panel_size_m"]
    screen = [[reference["panel_x_m"], reference["ue_xyz_m"][1] + offset, height / 2]]
    model = InF(carrier, antenna, antenna, direction="downlink", factory_scenario="SH", device="cpu",
                hall_dimensions=(300, 150, 10), clutter_density=0.20, clutter_size=10.0, clutter_height=2.0,
                enable_pathloss=True, enable_shadow_fading=True, enable_blockage=True, spec_version="19.2",
                blockage_screen_centers=screen, blockage_screen_widths=[width], blockage_screen_heights=[height])
    model.set_topology(ut_loc=ue, bs_loc=bs, ut_orientations=torch.zeros_like(ue),
                       bs_orientations=torch.zeros_like(bs), ut_velocities=torch.zeros_like(ue), los=True)
    coeff, delay = model(num_time_samples=1, sampling_frequency=20.0)
    a = coeff.numpy().ravel()
    tau = delay.numpy().ravel().astype(float)
    # Sionna returns excess delay. Restore time of flight for the common waveform clock.
    distance = np.linalg.norm(np.subtract(reference["gnb_xyz_m"], reference["ue_xyz_m"]))
    valid = np.abs(a) > 0
    return a[valid], tau[valid] + distance / 299_792_458


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=41)
    args = parser.parse_args()
    torch.set_num_threads(1)
    ref = json.loads((Path(__file__).parent / "arena2036/manifest.json").read_text())
    bins = ref["prbs"] * 12
    freq = (np.arange(bins) - bins // 2) * ref["subcarrier_spacing_hz"]
    basis = np.exp(-2j * np.pi * freq[:, None] * np.arange(ref["taps"]) / ref["sample_rate_hz"])
    fit = np.linalg.pinv(basis)
    low, high = np.array(ref["panel_center_y_range_m"]) - ref["ue_xyz_m"][1]
    positions = np.linspace(low, high, round((high - low) / ref["panel_step_m"]) + 1)
    records = []
    spreads, gains, errors = [], [], []
    for offset in positions:
        a, tau = realization(ref, float(offset), args.seed)
        if len(records) == 0:
            a_check, tau_check = realization(ref, float(offset), args.seed)
            np.testing.assert_array_equal(a, a_check)
            np.testing.assert_array_equal(tau, tau_check)
        h = np.exp(-2j * np.pi * freq[:, None] * tau) @ a
        taps = fit @ h
        power = np.mean(np.abs(h)**2)
        gains.append(10 * np.log10(power))
        errors.append(10 * np.log10(np.mean(np.abs(basis @ taps - h)**2) / power))
        weights = np.abs(a)**2
        spreads.append(np.sqrt(np.average((tau - np.average(tau, weights=weights))**2, weights=weights)) * 1e9)
        records.append(taps * ref["digital_scale"])
    data = np.asarray(records + records[-2:0:-1], dtype="<c8")
    if not np.isfinite(data).all() or np.ptp(gains) < 0.01:
        raise ValueError("expected finite, varying blocker response")
    payload = data.tobytes()
    profile = dict(snapshots=len(data), sha256=hashlib.sha256(payload).hexdigest(),
                   rms_delay_spread_ns=float(np.median(spreads)), worst_fit_nmse_db=float(max(errors)),
                   propagation_gain_db=[float(min(gains)), float(max(gains))],
                   max_digital_tap_l1=float(np.max(np.sum(np.abs(data), axis=1))))
    keys = ("carrier_hz", "sample_rate_hz", "subcarrier_spacing_hz", "prbs", "taps", "digital_scale",
            "ue_xyz_m", "gnb_xyz_m", "panel_size_m", "panel_x_m", "panel_center_y_range_m", "panel_step_m")
    manifest = {key:ref[key] for key in keys}
    manifest.update(solver="Sionna PHY " + version("sionna-no-rt") + " InF-SH / blockage model B",
                    spec="3GPP TR 38.901 v19.2.0", seed=args.seed, hall_dimensions_m=[300,150,10],
                    clutter_density=0.20, clutter_size_m=10, clutter_height_m=2, background_los=True,
                    pathloss=True, shadow_fading=True, torch_version=torch.__version__, numpy_version=np.__version__,
                    profiles={"inf-sh":profile})
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "inf-sh.cf32").write_bytes(payload)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(profile, indent=2))


if __name__ == "__main__":
    main()
