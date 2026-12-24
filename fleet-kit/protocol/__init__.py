"""Internal protocol v1: envelope, MCP registry, cost ledger, routing, alerts, metrics, restore drill check."""
import json, pathlib
STATES={"待领","待接手","已领","进行中","卡住","待审","完成","挂起","作废"}
ERRORS={None,"retryable","needs_human","r01","permission_denied"}
REQUIRED=["version","task_id","attempt","holder","lease_expires_at","state","acceptance","idempotency_key"]
def validate_envelope(e):
    if not isinstance(e,dict): return False,"retryable:envelope_not_object"
    for k in REQUIRED:
        if k not in e or e[k] in (None,"",[]): return False,f"retryable:missing:{k}"
    if not str(e["version"]).startswith("1."): return False,"retryable:unsupported_major"
    if e["state"] not in STATES: return False,"retryable:bad_state"
    if e.get("error_code") not in ERRORS: return False,"retryable:bad_error_code"
    if not isinstance(e["attempt"],int) or e["attempt"]<1: return False,"retryable:bad_attempt"
    return True,None  # unknown fields ignored
def correlation_id(e): return f"{e['task_id']}#{e['attempt']}"
class Registry:
    def __init__(self,tools): self.tools={t["name"]:t for t in tools}
    def check(self,name,confirmed_by=None,acceptor=None):
        t=self.tools.get(name)
        if t is None: return False,"permission_denied:unregistered_tool"
        if t.get("write") and confirmed_by!=acceptor: return False,"needs_human:write_confirm_required"
        return True,None
def confirm_decision(hours_waiting,confirmed):
    if confirmed: return "execute"
    if hours_waiting>=24: return "auto_reject_notify_acceptor"
    if hours_waiting>=4: return "remind_once"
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
    def __init__(self): self.seen={}
    def emit(self,cause,level,now_min):
        last=self.seen.get(cause)
        if last and now_min-last[0]<30 and level==last[1]: return None
        if last and level=="警告" and now_min-last[0]>=120: level="紧急"
        self.seen[cause]=(now_min,level); return level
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
