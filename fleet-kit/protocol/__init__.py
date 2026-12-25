"""Internal protocol v1: envelope, MCP registry, cost ledger, routing, alerts, metrics, restore drill check."""
import json, math, pathlib, re, threading
STATES={"待领","待接手","已领","进行中","卡住","待审","完成","挂起","作废"}
ERRORS={None,"retryable","needs_human","r01","permission_denied"}
REQUIRED=["version","task_id","attempt","holder","lease_expires_at","state","acceptance","idempotency_key"]
_VERSION=re.compile(r"1\.[0-9]+\.[0-9]+")
def _nonempty_str(v): return isinstance(v,str) and bool(v.strip())  # schema pattern \S
def _str_list(v): return isinstance(v,list) and all(_nonempty_str(x) for x in v)
def validate_envelope(e):
    # Mirrors docs/protocol/envelope.schema.json field for field; a value the
    # schema rejects must be rejected here and vice versa (zuse FAIL B3).
    if not isinstance(e,dict): return False,"retryable:envelope_not_object"
    for k in REQUIRED:
        if k not in e: return False,f"retryable:missing:{k}"
    if not isinstance(e["version"],str) or not _VERSION.fullmatch(e["version"]):
        return False,"retryable:bad_version"
    if not _nonempty_str(e["task_id"]): return False,"retryable:bad_task_id"
    if isinstance(e["attempt"],bool) or not isinstance(e["attempt"],int) or e["attempt"]<1:
        return False,"retryable:bad_attempt"
    if not _nonempty_str(e["holder"]): return False,"retryable:bad_holder"
    if not _nonempty_str(e["lease_expires_at"]): return False,"retryable:bad_lease_expires_at"
    if e["state"] not in STATES: return False,"retryable:bad_state"
    if not _str_list(e["acceptance"]) or not e["acceptance"]:
        return False,"retryable:bad_acceptance"
    if not _nonempty_str(e["idempotency_key"]): return False,"retryable:bad_idempotency_key"
    if "deliverables" in e and not _str_list(e["deliverables"]):
        return False,"retryable:bad_deliverables"
    if e.get("error_code") not in ERRORS: return False,"retryable:bad_error_code"
    if "correlation_id" in e and not _nonempty_str(e["correlation_id"]):
        return False,"retryable:bad_correlation_id"
    return True,None  # unknown fields ignored (schema sets no additionalProperties:false)
def correlation_id(e): return f"{e['task_id']}#{e['attempt']}"
class Registry:
    def __init__(self,tools): self.tools={t["name"]:t for t in tools}
    def check(self,name,confirmed_by=None,acceptor=None):
        t=self.tools.get(name)
        if t is None: return False,"permission_denied:unregistered_tool"
        # fail-closed: write needs a named confirmer who is the named acceptor;
        # None/None (or empty) must never compare equal into an allow.
        if t.get("write") and (not confirmed_by or not acceptor or confirmed_by!=acceptor):
            return False,"needs_human:write_confirm_required"
        return True,None
class ConfirmTracker:
    """Stateful write-confirmation: 4h reminder exactly once, one terminal state.

    Events are appended once per transition for the task-card event stream.
    Concurrent decide() calls are serialized; the first terminal decision
    (execute / auto_reject) wins and later calls return it unchanged.
    """
    def __init__(self):
        self._lock=threading.Lock(); self.reminded=False
        self.terminal=None; self.events=[]
    def decide(self,hours_waiting,confirmed):
        with self._lock:
            if self.terminal: return self.terminal
            # Deadline first: a confirmation arriving at/after 24h is late and
            # must not execute even if the auto-reject tick has not run yet.
            # Invalid elapsed time (negative/NaN/inf/non-number) fails closed.
            if not _valid_hours(hours_waiting) or hours_waiting>=24:
                self.terminal="auto_reject_notify_acceptor"
                self.events.append("auto_reject_24h")
                return self.terminal
            if confirmed:
                self.terminal="execute"; self.events.append("confirmed_execute")
                return self.terminal
            if hours_waiting>=4 and not self.reminded:
                self.reminded=True; self.events.append("remind_4h_once")
                return "remind_once"
            return "wait"
def _valid_hours(h):
    return isinstance(h,(int,float)) and not isinstance(h,bool) and math.isfinite(h) and h>=0
def confirm_decision(hours_waiting,confirmed,state=None):
    # Exactly-once reminder is impossible statelessly: without a tracker the
    # reminder window fails closed to "wait" instead of re-reminding forever.
    # Same deadline-first rule as ConfirmTracker: late confirmation rejects.
    if state is not None: return state.decide(hours_waiting,confirmed)
    if not _valid_hours(hours_waiting) or hours_waiting>=24:
        return "auto_reject_notify_acceptor"
    if confirmed: return "execute"
    return "wait"
UNITS=["tokens_in","tokens_out","points","usd","gpu_hours"]
class Ledger:
    def __init__(self): self.rows=[]; self.unknown=0
    def record(self,agent,task,model,**units):
        row={"agent":agent,"task":task,"model":model}
        for u in UNITS: row[u]=units.get(u)  # None=未知, 不折算
        self.rows.append(row); return row
    def view(self,key):
        out={}
        for r in self.rows:
            o=out.setdefault(r[key],{u:0 for u in UNITS}|{"count":0}); o["count"]+=1
            for u in UNITS:
                if r[u] is not None: o[u]+=r[u]
        return out
    def coverage(self,total_calls):
        return None if not total_calls else round(len(self.rows)/total_calls,4)
def route(table,task_type,failures=()):
    chain=table["routes"][task_type]
    for m in chain:
        if m not in failures: return m
    return None
def alert_level(kind,**kw):
    if kind=="db_down": return "紧急"
    if kind=="listener_killed":
        if kw.get("self_healed_minutes",99)<=1: return "提示"
        if kw.get("down_minutes",0)>5: return "紧急"
        return "警告"
    if kind in ("queue_oldest_over","backup_overdue"): return "警告"
    if kind=="cert_expiry_days":
        d=kw.get("days",999); return "紧急" if d<=3 else ("提示" if d<=14 else None)
    return "提示"
class AlertDedup:
    """Same-cause 30-min merge; 警告 escalates to 紧急 120 min after the FIRST
    unrecovered occurrence. Re-emitting every 30 min must not reset that
    clock, so first_seen is kept separately from last_emit."""
    def __init__(self):
        self.seen={}  # cause -> {first,last_emit,level}
        self._lock=threading.Lock()
    def emit(self,cause,level,now_min):
        with self._lock:
            st=self.seen.get(cause)
            if st is None:
                self.seen[cause]={"first":now_min,"last_emit":now_min,"level":level}
                return level
            eff=level
            if level=="警告" and now_min-st["first"]>=120: eff="紧急"
            if eff==st["level"] and now_min-st["last_emit"]<30: return None
            st["last_emit"]=now_min; st["level"]=eff
            return eff
    def recover(self,cause):
        # Recovery notice exactly once; clears first/last/level so a later
        # recurrence starts a fresh escalation clock.
        with self._lock:
            return "恢复" if self.seen.pop(cause,None) is not None else None
def metrics(rows):
    # rows: dicts, missing -> 未知
    def avg(k):
        v=[r[k] for r in rows if r.get(k) is not None]
        return round(sum(v)/len(v),3) if v else "未知"
    done=[r for r in rows if r.get("state")=="完成"]
    return {"completion_rate":round(len(done)/len(rows),4) if rows else "未知",
      "duration_avg":avg("duration_min"),"ack_latency_avg":avg("ack_min"),
      "lease_expiries":sum(1 for r in rows if r.get("lease_expired")),
      "outbound_304_ratio":avg("ratio_304"),"model_cost":"见成本账分单位"}
def drill_check(manifest,restored,sample_expected,sample_actual,rto_h,rpo_h,prod_new_notifications,prod_new_events):
    fails=[]
    for t in ("tasks","agents","secrets_meta"):
        if manifest.get(t)!=restored.get(t): fails.append(f"count:{t}")
    if len(sample_expected)!=20 or sample_expected!=sample_actual: fails.append("sample20_diff")
    if rto_h>4: fails.append("rto_over_4h")
    if rpo_h>24: fails.append("rpo_over_24h")
    if prod_new_notifications or prod_new_events: fails.append("prod_side_effects")
    return (not fails),fails
