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
    assert "armDelete(del, m.name)" in block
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
    # B-REPEAT-K1 release gate: arming clears released, only a real
    # keyup/pointerup sets it, confirm branch requires it before
    # deleteSecret, and repeat keydowns are filtered + reset dwell
    assert 'btn.dataset.released = ""' in arm
    assert 'del.onkeyup = () => { del.dataset.released = "1"; }' in block
    assert 'del.onpointerup = () => { del.dataset.released = "1"; }' in block
    assert 'if (btn.dataset.released !== "1")' in arm
    assert arm.index('btn.dataset.released !== "1"') < arm.index(
        "deleteSecret(btn, name)")
    rel_blocked = arm.split('btn.dataset.released !== "1"')[1].split(
        "deleteSecret(btn, name)")[0]
    assert "btn.dataset.armedAt = String(Date.now())" in rel_blocked
    assert "if (e.repeat)" in block
    assert "e.preventDefault()" in block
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
