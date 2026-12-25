# Lives in fleet-kit/tests/ so CI (fleet-kit.yml: pytest tests/ in fleet-kit/)
# actually collects it; root tests/ only runs test_taskflow_step1 (zuse FAIL B1).
import json,math,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from protocol import *
ROOT=pathlib.Path(__file__).resolve().parents[2]
def env(**kw):
    e={"version":"1.0.0","task_id":"t1","attempt":1,"holder":"wuse","lease_expires_at":"2026-12-25T00:00:00Z","state":"进行中","acceptance":["ok"],"idempotency_key":"k1"}
    e.update(kw); return e
def test_envelope():
    assert validate_envelope(env(extra_field=1))==(True,None)
    assert not validate_envelope(env(state="x"))[0]
    assert not validate_envelope({k:v for k,v in env().items() if k!="holder"})[0]
    assert correlation_id(env())=="t1#1"
    # B3: validator must reject everything envelope.schema.json rejects
    for bad in [env(version="1.x"),env(version="1.0"),env(version=1),env(version="2.0.0"),
                env(task_id=1),env(task_id=""),env(attempt=True),env(attempt=0),env(attempt=1.5),
                env(holder=""),env(holder=1),env(lease_expires_at=""),env(lease_expires_at=1),
                env(acceptance="ok"),env(acceptance=[]),env(acceptance=[""]),env(acceptance=[1]),
                env(idempotency_key=""),env(idempotency_key=1),
                env(deliverables="x"),env(deliverables=[1]),env(deliverables=[""]),
                env(error_code="x"),env(correlation_id=""),env(correlation_id=1),
                "x",[],None]:
        assert not validate_envelope(bad)[0],bad
    assert validate_envelope(env(deliverables=[],error_code=None,correlation_id="t1#1"))==(True,None)
    # schema file and validator agree on the tightened fields
    assert not validate_envelope(env(holder=" "))[0]
    assert not validate_envelope(env(acceptance=[" "]))[0]
    # schema<->validator sync pins (AMD second read): drift breaks this test
    schema=json.loads((ROOT/"docs/protocol/envelope.schema.json").read_text())
    assert schema["required"]==REQUIRED
    assert set(schema["properties"]["error_code"]["enum"])==ERRORS
    assert set(schema["properties"]["state"]["enum"])==STATES
    assert schema["properties"]["version"]["pattern"]==r"^1\.[0-9]+\.[0-9]+$"
    for k in ("task_id","holder","lease_expires_at","idempotency_key","correlation_id"):
        assert schema["properties"][k]["minLength"]==1
        assert schema["properties"][k]["pattern"]==r"\S"
def test_registry_and_confirm():
    reg=Registry(json.loads((ROOT/"docs/protocol/tool-registry.json").read_text())["tools"])
    assert not reg.check("nope")[0]
    assert not reg.check("tasks.update",confirmed_by="x",acceptor="guse")[0]
    assert reg.check("tasks.update",confirmed_by="guse",acceptor="guse")[0]
    # B2 counterexamples: fail-closed when either side is unnamed
    assert not reg.check("tasks.update")[0]  # None/None must not allow
    assert not reg.check("tasks.update",confirmed_by=None,acceptor="guse")[0]
    assert not reg.check("tasks.update",confirmed_by="guse",acceptor=None)[0]
    assert not reg.check("tasks.update",confirmed_by="",acceptor="")[0]
    # reminder exactly once, terminal state sticky, events once each
    st=ConfirmTracker()
    assert confirm_decision(3,False,state=st)=="wait"
    assert confirm_decision(4,False,state=st)=="remind_once"
    assert confirm_decision(5,False,state=st)=="wait"
    assert confirm_decision(23,False,state=st)=="wait"
    assert st.events==["remind_4h_once"]
    assert confirm_decision(24,False,state=st).startswith("auto_reject")
    assert confirm_decision(25,True,state=st).startswith("auto_reject")  # terminal wins
    assert st.events==["remind_4h_once","auto_reject_24h"]
    st2=ConfirmTracker()
    assert confirm_decision(4,True,state=st2)=="execute"
    assert confirm_decision(30,False,state=st2)=="execute"
    assert confirm_decision(4,False)=="wait"  # stateless: no repeat reminder
    assert confirm_decision(24,False).startswith("auto_reject")
    # B2: late confirmation at/after 24h must not execute, tick or no tick
    for h in (24,25,100):
        assert confirm_decision(h,True).startswith("auto_reject"),h
        stl=ConfirmTracker()
        assert confirm_decision(h,True,state=stl).startswith("auto_reject"),h
        assert stl.events==["auto_reject_24h"]
    assert confirm_decision(23.999,True)=="execute"
    assert confirm_decision(23.999,True,state=ConfirmTracker())=="execute"
    # invalid elapsed time fails closed, never executes
    for h in (-1,math.nan,math.inf,None,"5",True):
        assert confirm_decision(h,True).startswith("auto_reject"),h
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
    # B3 counterexample: 30-min re-emits must not reset the 2h escalation clock
    d2=AlertDedup()
    assert [d2.emit("q","警告",t) for t in (0,30,60,90,120)]==["警告"]*4+["紧急"]
    assert d2.emit("q","警告",130) is None  # escalated level deduped 30 min
    assert d2.emit("q","警告",150)=="紧急"
    assert d2.recover("q")=="恢复"; assert d2.recover("q") is None
    assert d2.emit("q","警告",160)=="警告"  # fresh clock after recovery
    d3=AlertDedup()
    assert d3.emit("r","警告",0)=="警告"; assert d3.emit("r","警告",95)=="警告"
    assert d3.emit("r","警告",121)=="紧急"; assert d3.emit("r","警告",125) is None
    assert metrics([{"state":"完成","duration_min":10}])["completion_rate"]==1.0
    s=[{"i":i} for i in range(20)]; m={"tasks":3,"agents":2,"secrets_meta":1}
    assert drill_check(m,m,s,s,1,12,0,0)==(True,[])
    assert not drill_check(m,m,s,s,5,12,1,0)[0]
