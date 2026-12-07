#include "dapp.h"
#include "src/xApp/e42_xapp_api.h"
#include "src/sm/rc_sm/rc_sm_id.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static int number(const char *text, long max, long *result)
{
  char *end;
  errno = 0;
  *result = strtol(text, &end, 0);
  return !errno && *text && !*end && *result >= 0 && *result <= max;
}

static bool supports(const e2_node_connected_xapp_t *node)
{
  for (size_t i = 0; i < node->len_rf; ++i) {
    const sm_ran_function_t *rf = &node->rf[i];
    if (rf->id != SM_RC_ID || rf->defn.type != RC_RAN_FUNC_DEF_E || !rf->defn.rc.ctrl) continue;
    const ran_func_def_ctrl_t *def = rf->defn.rc.ctrl;
    for (size_t j = 0; j < def->sz_seq_ctrl_style; ++j) {
      const seq_ctrl_style_t *s = &def->seq_ctrl_style[j];
      if (s->style_type == WVLA_PRB_STYLE && s->hdr == FORMAT_2_E2SM_RC_CTRL_HDR &&
          s->msg == FORMAT_2_E2SM_RC_CTRL_MSG && s->sz_seq_ctrl_act == 1 &&
          s->seq_ctrl_act[0].id == WVLA_PRB_ACTION) return true;
    }
  }
  return false;
}

int main(int argc, char **argv)
{
  long rnti, cap;
  if (argc < 3 || !number(argv[1], UINT16_MAX, &rnti) || !number(argv[2], 275, &cap)) {
    fprintf(stderr, "usage: wvla_prb_xapp RNTI CAP [-c flexric.conf -p sm_dir/]\n");
    return 2;
  }
  argv[2] = argv[0];
  fr_args_t args = init_fr_args(argc - 2, argv + 2);
  init_xapp_api(&args);
  e2_node_arr_xapp_t nodes = e2_nodes_xapp_api();
  int status = 1;
  if (nodes.len == 1 && supports(&nodes.n[0])) {
    ran_parameter_value_t values[2] = {{.type=INTEGER_RAN_PARAMETER_VALUE, .int_ran=rnti},
                                       {.type=INTEGER_RAN_PARAMETER_VALUE, .int_ran=cap}};
    seq_ran_param_t params[2] = {0};
    for (int i = 0; i < 2; i++) {
      params[i].ran_param_id = i + 1;
      params[i].ran_param_val.type = ELEMENT_KEY_FLAG_FALSE_RAN_PARAMETER_VAL_TYPE;
      params[i].ran_param_val.flag_false = &values[i];
    }
    e2sm_rc_ctrl_msg_frmt_1_t body = {.sz_ran_param=2, .ran_param=params};
    seq_ctrl_act_t action = {.ctrl_act_id=WVLA_PRB_ACTION, .ctrl_msg_frmt_1=&body};
    seq_ctrl_sma_t style = {.ctrl_style=WVLA_PRB_STYLE, .sz_seq_ctrl_act=1, .seq_ctrl_act=&action};
    rc_ctrl_req_data_t req = {.hdr.format=FORMAT_2_E2SM_RC_CTRL_HDR, .msg.format=FORMAT_2_E2SM_RC_CTRL_MSG,
                              .msg.frmt_2={.sz_seq_ctrl_sma=1, .action=&style}};
    if (control_sm_xapp_api(&nodes.n[0].id, SM_RC_ID, &req).success) {
      printf("WVLA_PRB xapp_ack rnti=%ld cap=%ld\n", rnti, cap);
      status = 0;
    }
  } else {
    fprintf(stderr, "Expected one E2 node advertising the WVLA PRB control style (connected=%u)\n", (unsigned)nodes.len);
  }
  free_e2_node_arr_xapp(&nodes);
  while (!try_stop_xapp_api()) usleep(1000);
  return status;
}
