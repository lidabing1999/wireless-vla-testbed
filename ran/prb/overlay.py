"""Apply the two project hooks to generated copies of the pinned OAI sources."""
from pathlib import Path
import sys

source, dest = map(Path, sys.argv[1:])
text = source.read_text()


def replace(old, new):
    global text
    if text.count(old) != 1:
        raise SystemExit(f"PRB adapter cannot locate the expected hook in {source.name}: {old[:65]}")
    text = text.replace(old, new)


if source.name == "ran_func_rc.c":
    replace("static void fill_rc_control(", '#include "rc_dapp.h"\n\nstatic void fill_rc_control(')
    replace("ctrl->sz_seq_ctrl_style = 2;", "ctrl->sz_seq_ctrl_style = 3;")
    anchor = "  fill_rc_conn_mode_mobility_ctrl(&ctrl->seq_ctrl_style[1]);"
    replace(anchor, anchor + "\n  wvla_prb_style(&ctrl->seq_ctrl_style[2]);")
    anchor = "  assert(ctrl->hdr.format == FORMAT_1_E2SM_RC_CTRL_HDR"
    replace(anchor, """  if (ctrl->hdr.format == FORMAT_2_E2SM_RC_CTRL_HDR) {
    if (!wvla_prb_control(ctrl))
      fprintf(stderr, "WVLA_PRB rejected malformed or unsupported control\\n");
    sm_ag_if_ans_t ans = {.type = CTRL_OUTCOME_SM_AG_IF_ANS_V0};
    ans.ctrl_out.type = RAN_CTRL_V1_3_AGENT_IF_CTRL_ANS_V0;
    return ans;
  }
""" + anchor)
else:
    text = '#include "dapp.h"\n' + text
    anchor = "    if (!get_rb_alloc(min_rb, rb_req, cand->bwp_start"
    replace(anchor, """    uint64_t policy = wvla_prb_policy(cand->UE->rnti);
    rb_req = wvla_prb_limit(policy, min_rb, rb_req);
""" + anchor)
    # Limit demand before distributing the remaining PRBs among other candidates.
    replace("                  max_rbSize,\n                  &tb_size,\n                  want);",
            "                  wvla_prb_limit(wvla_prb_policy(cand->UE->rnti), min_rb, max_rbSize),\n                  &tb_size,\n                  want);")
    anchor = "    COMMIT_UL_ALLOC(params, cand, rbStart, rbSize, mcs, n_scheduled);"
    replace(anchor, anchor + "\n    if (cand->scheduled) wvla_prb_grant(cand->UE->rnti, policy, rbSize);")
dest.write_text(text)
