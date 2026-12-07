/* Included by the pinned OAI RC service-model adapter. */
#include "dapp.h"

static void wvla_prb_style(seq_ctrl_style_t *style)
{
  style->style_type = WVLA_PRB_STYLE;
  style->name = cp_str_to_ba("WVLA uplink PRB control");
  style->hdr = FORMAT_2_E2SM_RC_CTRL_HDR;
  style->msg = FORMAT_2_E2SM_RC_CTRL_MSG;
  style->out_frmt = FORMAT_1_E2SM_RC_CTRL_OUT;
  style->sz_seq_ctrl_act = 1;
  style->seq_ctrl_act = calloc(1, sizeof(*style->seq_ctrl_act));
  AssertFatal(style->seq_ctrl_act, "Memory exhausted");
  seq_ctrl_act_2_t *a = style->seq_ctrl_act;
  a->id = WVLA_PRB_ACTION;
  a->name = cp_str_to_ba("Set uplink data grant limit");
  a->sz_seq_assoc_ran_param = 2;
  a->assoc_ran_param = calloc(2, sizeof(*a->assoc_ran_param));
  AssertFatal(a->assoc_ran_param, "Memory exhausted");
  a->assoc_ran_param[0].id = 1;
  a->assoc_ran_param[0].name = cp_str_to_ba("RNTI or zero for cell default");
  a->assoc_ran_param[1].id = 2;
  a->assoc_ran_param[1].name = cp_str_to_ba("Maximum PRBs or zero to clear");
}

static bool wvla_prb_control(const rc_ctrl_req_data_t *ctrl)
{
  if (ctrl->hdr.format != FORMAT_2_E2SM_RC_CTRL_HDR || ctrl->hdr.frmt_2.ue_id ||
      ctrl->msg.format != FORMAT_2_E2SM_RC_CTRL_MSG || ctrl->msg.frmt_2.sz_seq_ctrl_sma != 1)
    return false;
  const seq_ctrl_sma_t *s = ctrl->msg.frmt_2.action;
  if (s->ctrl_style != WVLA_PRB_STYLE || s->sz_seq_ctrl_act != 1 ||
      s->seq_ctrl_act->ctrl_act_id != WVLA_PRB_ACTION) return false;
  const e2sm_rc_ctrl_msg_frmt_1_t *msg = s->seq_ctrl_act->ctrl_msg_frmt_1;
  if (!msg || msg->sz_ran_param != 2) return false;
  int64_t value[2];
  for (int i = 0; i < 2; i++) {
    const seq_ran_param_t *p = &msg->ran_param[i];
    if (p->ran_param_id != (unsigned)i + 1 || p->ran_param_val.type != ELEMENT_KEY_FLAG_FALSE_RAN_PARAMETER_VAL_TYPE ||
        !p->ran_param_val.flag_false || p->ran_param_val.flag_false->type != INTEGER_RAN_PARAMETER_VALUE) return false;
    value[i] = p->ran_param_val.flag_false->int_ran;
  }
  if (value[0] < 0 || value[0] > UINT16_MAX || value[1] < 0 || value[1] > 275) return false;
  wvla_prb_set(value[0], value[1]);
  return true;
}
