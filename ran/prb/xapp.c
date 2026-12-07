#include "dapp.h"
#include "src/xApp/e42_xapp_api.h"
#include "src/sm/rc_sm/rc_sm_id.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <inttypes.h>
#include <string.h>
#include <time.h>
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

static int send_limit(long rnti, long cap)
{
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
      status = 0;
    }
  } else {
    fprintf(stderr, "Expected one E2 node advertising the WVLA PRB control style (connected=%u)\n", (unsigned)nodes.len);
  }
  free_e2_node_arr_xapp(&nodes);
  return status;
}

static uint64_t monotonic_ns(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t) ts.tv_sec * 1000000000 + ts.tv_nsec;
}

/* stdin accepts RNTI CAP per line. The dedicated output stream carries only
 * JSONL receipts, so FlexRIC diagnostics cannot be mistaken for control ACKs. */
static int serve(FILE *receipts, long max_prbs)
{
  e2_node_arr_xapp_t nodes = e2_nodes_xapp_api();
  bool ready = nodes.len == 1 && supports(&nodes.n[0]);
  free_e2_node_arr_xapp(&nodes);
  fprintf(receipts, "{\"ready\":%s}\n", ready ? "true" : "false");
  if (!ready) return 1;
  char *line = NULL;
  size_t capacity = 0;
  unsigned long seq = 0;
  while (getline(&line, &capacity, stdin) >= 0) {
    ++seq;
    char *save = NULL;
    char *a = strtok_r(line, " \t\r\n", &save);
    char *b = strtok_r(NULL, " \t\r\n", &save);
    long rnti, cap;
    if (!a || !b || strtok_r(NULL, " \t\r\n", &save) ||
        !number(a, UINT16_MAX, &rnti) || !number(b, max_prbs, &cap)) {
      fprintf(receipts, "{\"seq\":%lu,\"ack\":false,\"error\":\"invalid input\"}\n", seq);
      continue;
    }
    uint64_t begin = monotonic_ns();
    int rc = send_limit(rnti, cap);
    uint64_t end = monotonic_ns();
    fprintf(receipts, "{\"seq\":%lu,\"rnti\":%ld,\"cap\":%ld,\"ack\":%s,\"start_ns\":%" PRIu64
                      ",\"end_ns\":%" PRIu64 "}\n", seq, rnti, cap, rc ? "false" : "true", begin, end);
  }
  free(line);
  return ferror(stdin) ? 1 : 0;
}

int main(int argc, char **argv)
{
  long rnti = 0, cap;
  bool stream = argc >= 3 && strcmp(argv[1], "--stream") == 0;
  if (argc < 3 || (!stream && !number(argv[1], UINT16_MAX, &rnti)) || !number(argv[2], 275, &cap)) {
    fprintf(stderr, "usage: wvla_prb_xapp RNTI CAP | --stream BWP_SIZE [-c conf -p sm_dir/]\n");
    return 2;
  }
  FILE *receipts = NULL;
  if (stream) {
    int fd = dup(STDOUT_FILENO);
    if (fd < 0 || !(receipts = fdopen(fd, "w")) || dup2(STDERR_FILENO, STDOUT_FILENO) < 0) return 1;
    setvbuf(receipts, NULL, _IOLBF, 0);
  }
  argv[2] = argv[0];
  fr_args_t args = init_fr_args(argc - 2, argv + 2);
  init_xapp_api(&args);
  int status = stream ? serve(receipts, cap) : send_limit(rnti, cap);
  if (!stream && status == 0) printf("WVLA_PRB xapp_ack rnti=%ld cap=%ld\n", rnti, cap);
  while (!try_stop_xapp_api()) usleep(1000);
  if (receipts) fclose(receipts);
  return status;
}
