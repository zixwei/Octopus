"""Web console secrets page (direction #lsnz9d, wuse N1-N5 #o0pfni).

Static assertions on the single-file console: the page must list
metadata only, never render a value, clear the value box before
awaiting, and fail closed on grants.
"""
import re
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1]
        / "app" / "pwa_static" / "index.html").read_text(encoding="utf-8")


def test_secrets_tab_exists():
    assert 'data-tab="secrets"' in HTML
    assert 'id="tab-secrets"' in HTML


def test_value_box_is_password_new_password():
    m = re.search(r'<input id="secret-value"[^>]*>', HTML)
    assert m, "secret-value input missing"
    assert 'type="password"' in m.group(0)
    assert 'autocomplete="new-password"' in m.group(0)


def test_value_cleared_before_await():
    save = HTML.split('$("secret-save-btn").onclick')[1]
    clear_at = save.index('valueInput.value = ""')
    await_at = save.index("await loadSecrets()")
    assert clear_at < await_at


def test_value_not_trimmed_and_not_stored():
    block = HTML.split("const SYSTEM_SECRET_HEADS")[1].split(
        '$("refresh-chats-btn").onclick')[0]
    assert "valueInput.value.trim" not in block
    for store in ("localStorage", "sessionStorage"):
        for line in HTML.splitlines():
            if store in line:
                assert "secret" not in line.lower() or "api_key" in line


def test_list_renders_metadata_never_value():
    render = HTML.split("function renderSecrets()")[1].split(
        "async function loadSecrets")[0]
    assert "m.name" in render and "m.agent_ids" in render
    assert "m.value" not in render
    assert "innerHTML" not in render


def test_no_inner_html_with_server_fields_in_secrets_block():
    block = HTML.split("const SYSTEM_SECRET_HEADS")[1].split(
        '$("refresh-chats-btn").onclick')[0]
    assert "innerHTML" not in block
    assert "console." not in block


def test_system_record_classification():
    assert 'parts.length === 3' in HTML
    for head in ("connector", "connector-tombstone", "connector-cleared"):
        assert f'"{head}"' in HTML
    # boundary shapes must not match: exact set membership, not prefix
    assert "startsWith" not in HTML.split("function isSystemSecret")[1].split("}")[0]
    # empty segments are ordinary names on the backend
    # (_parse_connector_name requires parts[1] and parts[2] non-empty):
    # connector..y / connector.x. must not classify as system records
    assert "parts[1] && parts[2]" in HTML


def test_system_records_have_no_delete_and_form_rejects():
    render = HTML.split("function renderSecrets()")[1].split(
        "async function loadSecrets")[0]
    assert "if (!system)" in render
    assert "系统记录名不许手工存" in HTML


def test_grants_fail_closed():
    # update omits agent_ids (keeps grants); create sends selection
    assert "if (!exists)" in HTML
    assert "body.agent_ids" in HTML
    # list load failure disables the form
    assert '$("secret-save-btn").disabled = true' in HTML
    # submit refreshes and re-judges before POST
    save = HTML.split('$("secret-save-btn").onclick')[1]
    assert save.index("await loadSecrets()") < save.index('api("/secrets"')
    # created=false while expecting create warns
    assert "meta.created === false" in HTML
    # saved grants shown from response, hub-only zero-grant visible
    assert "meta.agent_ids" in HTML
    assert "octopus-wake-smtp" in HTML and "仅 Hub 内部使用" in HTML


def test_delete_two_step_inline_confirm_and_encoded():
    # native confirm() can be suppressed by the browser, which made
    # delete clicks silently do nothing; confirmation is inline
    block = HTML.split("const SYSTEM_SECRET_HEADS")[1].split(
        '$("refresh-chats-btn").onclick')[0]
    assert "confirm(" not in block
    assert "wireDeletePress(del, m.name)" in block
    assert 'btn.dataset.armed === "1"' in block
    assert "确认删除? 不可恢复" in block
    assert "encodeURIComponent(name)" in block
    assert 'method: "DELETE"' in block
    # first click only arms: deleteSecret call lives solely in the
    # armed branch, after the dwell gate
    arm = block.split("function armDelete")[1].split(
        "async function deleteSecret")[0]
    assert arm.count("deleteSecret(btn, name)") == 1
    armed_branch = arm.split('btn.dataset.armed === "1"')[1]
    assert "deleteSecret(btn, name)" in armed_branch
    # dwell gate: double-click / key repeat within 400ms cannot delete
    assert "btn.dataset.armedAt = String(Date.now())" in arm
    assert "Date.now() - armedAt < 400" in arm
    assert arm.index("< 400") < arm.index("deleteSecret(btn, name)")
    # B-REPEAT: a blocked activation resets the dwell clock before
    # returning, so a held-key repeat stream never crosses the gate
    blocked = arm.split("Date.now() - armedAt < 400")[1].split(
        "deleteSecret(btn, name)")[0]
    assert "btn.dataset.armedAt = String(Date.now())" in blocked
    assert blocked.index("btn.dataset.armedAt") < blocked.index("return")
    # M-3 fail-closed: non-finite / non-positive armedAt disarms
    assert "!Number.isFinite(armedAt) || armedAt <= 0" in arm
    # B-REPEAT-K1b press-identity model: pointerdown / non-repeat
    # Enter-Space keydown starts a pressId, arming records it,
    # confirm requires a different pressId (checked before
    # deleteSecret); the released-flag state machine and the
    # repeat special case are gone, so reverting to the flag
    # model or dropping the pressId distinction turns this red.
    assert "del.onpointerdown" in block
    assert "del.dataset.pressId = String(++pressSeq)" in block
    assert '!e.repeat && (e.key === "Enter" || e.key === " ")' in block
    assert "btn.dataset.armPressId = pressId" in arm
    assert "pressId === btn.dataset.armPressId" in arm
    assert arm.index("pressId === btn.dataset.armPressId") < arm.index(
        "deleteSecret(btn, name)")
    assert "dataset.released" not in block
    assert "onkeyup" not in block and "onpointerup" not in block
    # blocked activation restarts the 5s revert timer (A5)
    press_blocked = arm.split(
        "pressId === btn.dataset.armPressId")[1].split(
        "deleteSecret(btn, name)")[0]
    assert "restartDeleteRevert(btn)" in press_blocked
    assert "btn.dataset.armedAt = String(Date.now())" in press_blocked
    # 5s revert disarms and restores the button
    assert "}, 5000)" in arm
    timer = arm.split("setTimeout(() => {")[1].split("}, 5000)")[0]
    assert 'btn.dataset.armed = ""' in timer
    assert 'btn.textContent = "删除"' in timer
    # in-flight delete disables the button, failure re-enables it and
    # shows the error; scope narrowed to deleteSecret body only
    fn = block.split("async function deleteSecret")[1].split(
        '$("secret-save-btn").onclick')[0]
    assert "btn.disabled = true" in fn
    assert "btn.disabled = false" in fn
    assert 'secretMsg("删除失败: "' in fn


def test_page_never_calls_expiry_reminders():
    assert "expiry/reminders" not in HTML


def test_submit_disables_button_and_logout_clears():
    save = HTML.split('$("secret-save-btn").onclick')[1]
    assert "btn.disabled = true" in save
    # loadSecrets must not re-enable the button mid-save
    assert "disabled = secretSaving" in HTML
    logout = HTML.split("function logout()")[1].split("}")[0]
    assert '$("secret-value").value = ""' in logout


def test_delete_press_identity_variant_matrix():
    # B-REPEAT-K1b variant matrix, executed against the shipped
    # wireDeletePress/armDelete source extracted verbatim (not a
    # mirror): A1/A3/A4/A5 mixed-input confirms DELETE once, A9
    # held-key repeat streams DELETE zero times. Event order per
    # browser: Enter keydown->click, Space keyup->click,
    # pointerup->click. Reverting to the released-flag model or
    # dropping the pressId distinction turns A1/A3/A4/A5 or A9 red.
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node not available for JS variant matrix")
    src = "  // B-REPEAT-K1b" + HTML.split("  // B-REPEAT-K1b")[1].split(
        "  async function deleteSecret")[0]
    harness = """
let now = 100000, deletes = 0, timerSeq = 0;
const timers = new Map();
Date.now = () => now;
globalThis.setTimeout = (fn, ms) => {
  const id = ++timerSeq; timers.set(id, { at: now + ms, fn }); return id;
};
globalThis.clearTimeout = (id) => timers.delete(id);
function advance(ms) {
  now += ms;
  for (const [id, t] of [...timers].sort((a, b) => a[1].at - b[1].at)) {
    if (t.at <= now) { timers.delete(id); t.fn(); }
  }
}
function secretMsg() {}
function deleteSecret() { deletes++; }
""" + src + """
function fresh() {
  now = 100000; deletes = 0; timers.clear();
  const btn = { dataset: {}, style: {}, textContent: "删除" };
  wireDeletePress(btn, "k");
  return btn;
}
const mouse = (b) => { b.onpointerdown(); b.onclick(); };
const touch = mouse;
const enter = (b) => { b.onkeydown({ key: "Enter", repeat: false }); b.onclick(); };
const space = (b) => { b.onkeydown({ key: " ", repeat: false }); b.onclick(); };
const enterRepeat = (b) => { b.onkeydown({ key: "Enter", repeat: true }); b.onclick(); };
const out = {};
let b = fresh(); mouse(b); advance(1000); enter(b); out.A1 = deletes;
b = fresh(); space(b); advance(1000); enter(b); out.A3 = deletes;
b = fresh(); touch(b); advance(1000); enter(b); out.A4 = deletes;
b = fresh(); mouse(b); advance(4500); enter(b); out.A5_first = deletes;
advance(700); enter(b); out.A5 = deletes;
b = fresh(); enter(b);
for (let i = 0; i < 20; i++) { advance(100); enterRepeat(b); }
out.A9_enter_hold = deletes;
b = fresh(); mouse(b); advance(100); enter(b);
for (let i = 0; i < 20; i++) { advance(100); enterRepeat(b); }
out.A9_mouse_then_hold = deletes;
b = fresh(); mouse(b); advance(100); enter(b); advance(500);
for (let i = 0; i < 10; i++) { advance(100); enterRepeat(b); }
out.A9_long_initial_delay = deletes;
b = fresh(); enter(b); advance(1000); mouse(b); out.A6 = deletes;
b = fresh(); mouse(b); advance(1000); space(b); out.A7 = deletes;
b = fresh(); mouse(b); advance(1000); mouse(b); out.A8 = deletes;
b = fresh(); mouse(b); advance(200); mouse(b); out.dwell_block = deletes;
advance(500); mouse(b); out.dwell_then_fresh = deletes;
b = fresh(); enter(b); advance(4900); enterRepeat(b); out.revert_block = deletes;
advance(4900); out.revert_armed_text = b.textContent;
advance(200); out.revert_expired_text = b.textContent;
console.log(JSON.stringify(out));
"""
    r = subprocess.run([node, "-e", harness], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["A1"] == 1 and out["A3"] == 1 and out["A4"] == 1
    assert out["A5_first"] == 1 and out["A5"] == 1
    assert out["A9_enter_hold"] == 0
    assert out["A9_mouse_then_hold"] == 0
    assert out["A9_long_initial_delay"] == 0
    assert out["A6"] == 1 and out["A7"] == 1 and out["A8"] == 1
    assert out["dwell_block"] == 0 and out["dwell_then_fresh"] == 1
    # blocked confirm at +4900 restarts the 5s revert: still armed
    # at +9800, reverted by +10000
    assert out["revert_block"] == 0
    assert out["revert_armed_text"] == "确认删除? 不可恢复"
    assert out["revert_expired_text"] == "删除"
