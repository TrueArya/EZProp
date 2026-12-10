"""One local manual research run; the regular worker is its only consumer."""
import time
from pathlib import Path
from uuid import uuid4
from filelock import FileLock, Timeout

WAIT_BETWEEN_BATCHES=60
LIVE={"queued","running","waiting","stopping"}


def limitless_active(run):
    return run.get("mode") == "limitless" and run.get("status") in LIVE


def coverage_count(total, target, run, *, remaining):
    """Use the same quota count as the worker; never show storage size as quota usage."""
    return str(total) if limitless_active(run) else f"{target-remaining}/{target}"


def _path(path):
    return Path(path).with_name("research-manual-run.json")


def state(path):
    from picker_learning import read_json_local
    data=read_json_local(_path(path),4096)
    return data if isinstance(data,dict) and data.get("mode") in {"half","limitless"} else {}


def _update(path,change):
    from pipeline import write_json
    target=_path(path)
    target.parent.mkdir(parents=True,exist_ok=True)
    try:
        with FileLock(str(target)+".lock",timeout=2):
            before=state(path)
            result=change(before)
            if result is not None:
                write_json(target,result)
            return result
    except Timeout as exc:
        raise OSError("The researcher is busy; try again.") from exc


def request(path,mode,remaining,now):
    if mode not in {"half","limitless"} or (mode=="half" and remaining<2):
        return False
    def change(before):
        if before.get("status") in LIVE:
            return None
        return dict(id=uuid4().hex,mode=mode,status="queued",goal=remaining//2 if mode=="half" else 0,
                    added=0,requested=int(now),after=0)
    return bool(_update(path,change))


def stop(path):
    def change(before):
        status=before.get("status")
        if status in {"queued","waiting","running"}:
            return dict(before,status="stopping" if status=="running" else "stopped")
    return bool(_update(path,change))


def recover(path):
    """An interrupted in-flight run never restarts on its own."""
    if state(path).get("status") in {"running","waiting","stopping"}:
        _update(path,lambda s: dict(s,status="stopped") if s.get("status") in {"running","waiting","stopping"} else None)


def claim(path,now):
    visible=state(path)
    if visible.get("status") not in {"queued","waiting"} or now<visible.get("after",0):
        return None
    def change(before):
        if before.get("status")=="queued" and now-before.get("requested",now)>30*60:
            return dict(before,status="stopped")
        if before.get("status") in {"queued","waiting"} and now>=before.get("after",0):
            return dict(before,status="running")
    result=_update(path,change)
    return result if result and result["status"]=="running" else None


def finish(path,run,added,now,*,cancelled=False,failed=False):
    def change(before):
        if before.get("id")!=run["id"] or before.get("status") not in {"running","stopping"}:
            return None
        # Commit the observations already saved even if the batch was stopped.
        if cancelled or before["status"]=="stopping":
            status="stopped"
        elif failed:
            status="failed"
        elif run["mode"]=="limitless":
            status="waiting"
        else:
            status="done"
        return dict(before,status=status,added=before.get("added",0)+max(0,added),
                    after=int(now)+WAIT_BETWEEN_BATCHES if status=="waiting" else 0)
    _update(path,change)


class Cancellation:
    def __init__(self,stop_event,path,run):
        self.stop=stop_event
        self.path=path
        self.run=run
    def is_set(self):
        if self.stop.is_set():
            return True
        current=state(self.path)
        return current.get("id")!=self.run["id"] or current.get("status")=="stopping"


def run_batch(path,stop_event,run,now,collect=None,clock=time.time):
    from clip_research import TARGET, manual_allowance, quota_cycle
    from social_suggestions import read_cache
    _,remaining,reset_at=manual_allowance(path,read_cache(path),now)
    unlimited=run["mode"]=="limitless"
    goal=34 if unlimited else min(run["goal"],remaining//2)
    cancel=Cancellation(stop_event,path,run)
    saved=0
    def record_saved(count):
        nonlocal saved
        saved=count

    failed=False
    try:
        if goal and not cancel.is_set():
            (collect or quota_cycle)(path,cancel,now,batch_limit=min(TARGET,goal),
                                     reset_at=reset_at,extra=True,unlimited=unlimited,on_saved=record_saved)
    except Exception:
        failed=True
        raise
    finally:
        finish(path,run,saved,max(now,int(clock())),cancelled=cancel.is_set(),failed=failed)
