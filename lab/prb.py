"""Build the FlexRIC xApp and run it against the local E2-enabled gNB."""
import json
import os
import subprocess
from pathlib import Path

from common import ROOT, RUNTIME, command, fetch, lock, output, validate_site, write_file

BASE = RUNTIME / "ran"
FLEX_BUILD = BASE / "flexbuild"
RIC = FLEX_BUILD / "examples/ric/nearRT-RIC"
XAPP = FLEX_BUILD / "wvla_prb_xapp"
SM_DIR = BASE / "prb-sm"
CONF = BASE / "prb-flexric.conf"
GNB = BASE / "e2build/nr-softmodem"


def prepare(jobs):
    from install import prepare_ran
    with lock(RUNTIME / "locks/prb-prepare"):
        oai = fetch("oai")
        relative = "openair2/E2AP/flexric"
        flex = oai / relative
        pinned = output("git", "-C", oai, "rev-parse", f"HEAD:{relative}")
        archive = flex / ".archive-commit"
        if archive.is_file():
            if archive.read_text().strip() != pinned:
                raise ValueError("cached FlexRIC revision does not match OAI")
        else:
            command("git", "-C", oai, "submodule", "update", "--init", "--checkout", "--", relative)
        env = os.environ | {"CC": os.environ.get("CC", "gcc-12"), "CXX": os.environ.get("CXX", "g++-12")}
        command("cmake", "-S", flex, "-B", FLEX_BUILD, "-G", "Ninja",
                f"-DCMAKE_PROJECT_FlexRIC_INCLUDE={ROOT / 'ran/prb/flex.cmake'}",
                "-DE2AP_VERSION=E2AP_V2", "-DKPM_VERSION=KPM_V2_03", "-DUNIT_TEST=FALSE",
                "-DXAPP_DB=SQLITE3_XAPP", env=env)
        command("cmake", "--build", FLEX_BUILD, "--parallel", jobs, "--target", "nearRT-RIC", "wvla_prb_xapp", "rc_sm")
        SM_DIR.mkdir(exist_ok=True)
        plugin = SM_DIR / "librc_sm.so"
        target = FLEX_BUILD / "src/sm/rc_sm/librc_sm.so"
        if not plugin.exists():
            plugin.symlink_to(target)
        write_file(CONF, "[NEAR-RIC]\nNEAR_RIC_IP = 127.0.0.1\n\n[XAPP]\nDB_DIR = /tmp/\n", 0o644)
        prepare_ran(jobs, prb=True)


def arguments():
    return ["-c", str(CONF), "-p", str(SM_DIR) + "/"]


def configure(site_path, enabled, telemetry=False):
    with lock(site_path.with_suffix(".lock")):
        site = json.loads(site_path.read_text())
        if telemetry or not enabled:
            site["grant_telemetry"] = enabled
        if not telemetry or enabled:
            site["prb_control"] = enabled
        validate_site(site)
        write_file(site_path, json.dumps(site, indent=2) + "\n")


def stream(site):
    from common import RADIO_PRESETS
    if not site["prb_control"]:
        raise ValueError("enable PRB control and start the E2 gNB first")
    command(XAPP, "--stream", RADIO_PRESETS[site["radio_preset"]][0], *arguments())


def set_limit(site, rnti, cap):
    from common import RADIO_PRESETS
    if not site["prb_control"]:
        raise ValueError("enable PRB control and start the E2 gNB first")
    if cap > RADIO_PRESETS[site["radio_preset"]][0]:
        raise ValueError("requested PRBs exceed the active BWP")
    try:
        command(XAPP, rnti, cap, *arguments(), timeout=25)
    except subprocess.TimeoutExpired as error:
        raise ValueError("no E2 control response within 25 seconds; check ric.log and gnb.log") from error
