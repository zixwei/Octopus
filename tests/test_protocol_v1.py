import json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"fleet-kit"))
from protocol import *
ROOT=pathlib.Path(__file__).resolve().parents[1]
def env(**kw):
    e={"version":"1.0.0","task_id":"t1","attempt":1,"holder":"wuse","lease_expires_at":"2026-12-25T00:00:00Z","state":"进行中","acceptance":["ok"],"idempotency_key":"k1"}
    e.update(kw); return e
def test_envelope():
    assert validate_envelope(env(extra_field=1))==(True,None)
    assert not validate_envelope(env(state="x"))[0]
    assert not validate_envelope({k:v for k,v in env().items() if k!="holder"})[0]
    assert correlation_id(env())=="t1#1"
def test_registry_and_confirm():
    reg=Registry(json.loads((ROOT/"docs/protocol/tool-registry.json").read_text())["tools"])
    assert not reg.check("nope")[0]
    assert not reg.check("tasks.update",confirmed_by="x",acceptor="guse")[0]
    assert reg.check("tasks.update",confirmed_by="guse",acceptor="guse")[0]
    assert confirm_decision(4,False)=="remind_once"
    assert confirm_decision(24,False).startswith("auto_reject")
def test_ledger_routing():
    led=Ledger(); led.record("wuse","t1","DeepSeek-V4.1-Flash",tokens_in=10,usd=0.01)
    led.record("wuse","t2","Qwen4-35B-A3B",tokens_in=5,points=2)
    assert led.view("agent")["wuse"]["tokens_in"]==15
    assert led.coverage(4)==0.5
    table=json.loads((ROOT/"docs/protocol/model-routing.json").read_text())
    assert route(table,"summary",failures={"DeepSeek-V4.1-Flash"})=="Qwen4-35B-A3B"
def test_alerts_metrics_drill():
    assert alert_level("db_down")=="紧急"
    assert alert_level("listener_killed",self_healed_minutes=0.5)=="提示"
    assert alert_level("cert_expiry_days",days=3)=="紧急"
    d=AlertDedup(); assert d.emit("db","紧急",0)=="紧急"; assert d.emit("db","紧急",10) is None
    assert metrics([{"state":"完成","duration_min":10}])["completion_rate"]==1.0
    s=[{"i":i} for i in range(20)]; m={"tasks":3,"agents":2,"secrets_meta":1}
    assert drill_check(m,m,s,s,1,12,0,0)==(True,[])
    assert not drill_check(m,m,s,s,5,12,1,0)[0]
