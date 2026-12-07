"""Choose one control action per simulator tick with at most one request in flight."""
from collections import deque


def lead_steps(strategy, replan, lead, clock):
    if strategy == "chunk":
        if lead not in (None, 0):
            raise ValueError("a prefetch lead requires --action-update prefetch")
        return 0
    if strategy != "prefetch" or clock != "realtime":
        raise ValueError("prefetch requires the realtime control clock")
    lead = min(2, replan) if lead is None else lead
    if not 1 <= lead <= replan:
        raise ValueError("prefetch lead must be between 1 and replan steps")
    return lead


class ActionChunks:
    def __init__(self, replan, lead):
        self.replan = replan
        self.lead = lead
        self.plan = deque()
        self.committed = 0

    def next(self, clock, client, observation):
        if clock.pending is None and len(self.plan) <= self.lead:
            self.committed = 0
            clock.submit(client, observation(), clock.finished, len(self.plan))

        skipped = replaced = 0
        if clock.pending is not None:
            chunk = clock.receive()
            if chunk is not None:
                if len(chunk) < self.replan:
                    raise ValueError(f"policy returned {len(chunk)} actions, expected at least {self.replan}")
                skipped = self.committed
                replaced = len(self.plan)
                self.plan.clear()
                self.plan.extend((clock.request, i, chunk[i]) for i in
                                 range(skipped, min(skipped + self.replan, len(chunk))))

        pending = clock.request if clock.pending is not None else None
        fields = dict(pending_request=pending, skipped_prefix=skipped, replaced_actions=replaced,
                      executed_request=None, action_index=None)
        if self.plan:
            request, index, action = self.plan.popleft()
            fields.update(executed_request=request, action_index=index)
            if pending is not None:
                self.committed += 1
            return action.tolist(), "policy", fields
        return clock.hold(), "hold", fields
