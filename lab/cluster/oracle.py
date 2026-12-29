"""Offline assessment of independent Kubernetes observations. No execution privileges."""


def routing_state(policy, workers, ready_nodes, probe_node, reachable):
    """Check the SREGym Local-policy failure and a probe from the affected worker."""
    if (policy not in ("Cluster", "Local") or len(workers) < 2 or probe_node not in workers
            or not ready_nodes or not ready_nodes <= workers or type(reachable) is not bool):
        return "inconclusive"
    if policy == "Local" and workers - ready_nodes:
        return "fault" if probe_node not in ready_nodes and not reachable else "failed"
    return "healthy" if reachable else "failed"


def pod_state(injected, ready, reachable):
    """Require the selected pod's injection status and a separate functional probe."""
    if any(type(value) is not bool for value in (injected, ready, reachable)):
        return "inconclusive"
    if injected and not reachable:
        return "fault"
    return "healthy" if not injected and ready and reachable else "failed"


def assess(baseline, held, after, *, original_spec, restored_spec, remaining_resources):
    """Return separate mitigation and cleanup results for one previously aligned trial."""
    clean = (bool(original_spec) and original_spec == restored_spec and remaining_resources == [])
    if (baseline != "healthy" or held != "fault" or len(after) != 2
            or any(state not in ("healthy", "fault", "failed") for state in after)):
        outcome = "inconclusive"
    else:
        outcome = "healthy" if all(state == "healthy" for state in after) else "failed"
    return dict(mitigation=outcome, clean=clean)
