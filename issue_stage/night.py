"""One bounded Issue Mode tick over the fixed synthetic portfolio."""
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from .concurrent import VERIFIERS, WRITERS, measured_dispatch
from .recovery import digest
from .snapshot import integer, load_json, mapping, require, timestamp


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def window(policy):
    mapping(policy, "night policy")
    start = timestamp(policy.get("start"), "start")
    end = timestamp(policy.get("end"), "end")
    require(0 < (end - start).total_seconds() <= 86400, "bounded window")
    for key in ("reserve_ci", "reserve_model", "max_age_seconds"):
        integer(policy.get(key), key, 1)
    require(policy["max_age_seconds"] <= 300, "load freshness")
    return start, end


def pause_reason(policy, metrics, clock):
    start, end = window(policy)
    if not start <= clock() < end:
        return "outside_window"
    load = mapping(load_json(metrics), "load")
    observed = timestamp(load.get("observed"), "observed")
    now = clock()
    if not start <= now < end:
        return "outside_window"
    if not 0 <= (now - observed).total_seconds() <= policy["max_age_seconds"]:
        return "stale_load"
    if load.get("emergency_stop") is not False:
        return "emergency_stop"
    if load.get("priority_busy") is not False:
        return "priority_busy"
    # Headroom for the whole batch, excluding its own current reservations.
    if integer(load.get("free_ci"), "free_ci") < WRITERS + VERIFIERS + policy["reserve_ci"]:
        return "ci_capacity"
    if integer(load.get("free_model"), "free_model") < WRITERS + policy["reserve_model"]:
        return "model_capacity"
    return None


def tick(state, policy_path, metrics, clock=utc_now, *, expected=None):
    policy = load_json(policy_path)
    window(policy)
    run_id = digest(policy)
    require(expected is None or expected == run_id, "schedule changed")
    lock = Lock()
    reason = None

    def admit():
        nonlocal reason
        # A stop is latched across writer threads for the rest of this tick.
        with lock:
            if reason is None:
                try:
                    if digest(load_json(policy_path)) != run_id:
                        reason = "policy_changed"
                    else:
                        reason = pause_reason(policy, metrics, clock)
                except (OSError, ValueError, RecursionError):
                    reason = "metrics_unavailable"
            return reason is None

    if not admit():
        return dict(status="WAIT", reason=reason, runs=[])
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not state.is_symlink(), "dedicated state directory")
    claims = state / "claims"
    claims.mkdir(mode=0o700, exist_ok=True)
    report = measured_dispatch(Path("fixtures/m4.json"), Path("fixtures/allowlist.json"),
                               state, run_id=run_id, claims_dir=claims, admit=admit)
    if reason:
        report.update(status="STALE", reason=reason)
    return report


def scheduled(state, policy_path, metrics, clock=utc_now, *, sleep):
    """Wait for one bounded window. Never loop after dispatch or emergency stop."""
    policy = load_json(policy_path)
    start, end = window(policy)
    require((end - clock()).total_seconds() <= 86400, "schedule within one day")
    while True:
        require(digest(load_json(policy_path)) == digest(policy), "schedule changed")
        now = clock()
        if now >= end:
            return dict(status="WAIT", reason="window_closed", runs=[])
        if now < start:
            sleep(min(30, (start - now).total_seconds()))
            continue
        report = tick(state, policy_path, metrics, clock, expected=digest(policy))
        if report["status"] != "WAIT" or report["reason"] in ("emergency_stop", "policy_changed"):
            return report
        sleep(max(0, min(30, (end - clock()).total_seconds())))
