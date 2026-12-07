"""Configure and materialize the bundled SISO VRTSIM channel profiles."""
import hashlib
import json
import math
from pathlib import Path
import struct

PRESETS = ("off", "factory-clear", "factory-crossing", "inf-sh")
DYNAMIC = ("factory-crossing", "inf-sh")
BUNDLE = Path(__file__).resolve().parents[1] / "ran/channels/arena2036"


def validate_channel(raw, radio_preset):
    if not isinstance(raw, dict) or raw.get("preset") not in PRESETS:
        raise ValueError(f"channel.preset must be one of {', '.join(PRESETS)}")
    preset = raw["preset"]
    fields = {"preset"}
    if preset != "off":
        fields.add("loss_db")
    if preset in DYNAMIC:
        fields.add("snapshot_ms")
    if extra := raw.keys() - fields:
        raise ValueError(f"{preset} does not use channel fields {sorted(extra)}")
    if preset == "off":
        return {"preset": preset}
    if radio_preset != "siso20":
        raise ValueError("the bundled factory channels require radio_preset siso20 (20 MHz, one antenna)")
    loss = raw.get("loss_db", 0.0)
    if type(loss) not in (int, float) or not math.isfinite(loss) or loss < 0:
        raise ValueError("channel.loss_db must be a finite, nonnegative attenuation in dB")
    settings = {"preset": preset, "loss_db": float(loss)}
    if preset in DYNAMIC:
        interval = raw.get("snapshot_ms", 50)
        if type(interval) is not int or interval < 1:
            raise ValueError("channel.snapshot_ms must be a positive integer in milliseconds")
        settings["snapshot_ms"] = interval
    return settings


def replay_config(settings, center_hz, logs):
    """Return VRTSIM YAML and the matching gNB handshake selection for each UE."""
    preset = settings["preset"]
    if preset == "off":
        return "  cirdb: 0", dict(model_id=0, ds_ns=1.0, speed_mps=1.5)
    bundle = BUNDLE.parent / "tr38901" if preset == "inf-sh" else BUNDLE
    manifest = json.loads((bundle / "manifest.json").read_text())
    profile = manifest["profiles"][preset]
    data = (bundle / (preset + ".cf32")).read_bytes()
    if center_hz != manifest["carrier_hz"] or manifest["sample_rate_hz"] != 23_040_000:
        raise ValueError("factory channel frequency or sampling rate does not match the siso20 carrier")
    if (manifest["taps"] != 8 or len(data) != 8 * manifest["taps"] * profile["snapshots"]
            or hashlib.sha256(data).hexdigest() != profile["sha256"]):
        raise ValueError(f"incomplete or inconsistent factory channel bundle: {preset}")
    gain = 10.0 ** (-settings["loss_db"] / 20.0)
    if gain != 1.0:
        data = b"".join(struct.pack("<ff", re * gain, im * gain) for re, im in struct.iter_unpack("<ff", data))
    binary = logs / "channel.cf32"
    sidecar = logs / "channel.yaml"
    binary.write_bytes(data)
    # OAI requires a slot in 0..5. Use the file-replay slot for external CIRs.
    # The manifest and receipt identify their physical source. The UE is stationary.
    selection = dict(model_id=5, ds_ns=profile["rms_delay_spread_ns"], speed_mps=0.0)
    entry = dict(**selection, n_tx=1, n_rx=1, L=manifest["taps"], S=profile["snapshots"],
                 fs_hz=manifest["sample_rate_hz"], snapshot_dt_s=settings.get("snapshot_ms", 1000) / 1000,
                 pair_order=0, offset_bytes=0, nbytes=len(data))
    sidecar.write_text(json.dumps({"entries": [entry]}, indent=2) + "\n")
    receipt = dict(**settings, source_model=manifest["solver"], direction="ul+dl", carrier_hz=center_hz, **entry,
                   source_sha256=profile["sha256"], replay_sha256=hashlib.sha256(data).hexdigest())
    (logs / "channel.json").write_text(json.dumps(receipt, indent=2) + "\n")
    options = dict(cirdb=1, cirdb_file=str(binary), cirdb_yaml=str(sidecar),
                   cirdb_model_id=selection["model_id"], cirdb_ds_ns=selection["ds_ns"], cirdb_speed_mps=0.0)
    print(f"VRTSIM channel: {preset}, {entry['S']} snapshot(s), {settings['loss_db']:g} dB extra loss",
          flush=True)
    return "\n".join(f"  {key}: {json.dumps(value)}" for key, value in options.items()), selection
