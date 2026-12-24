"""Hub upgrade items 5/7/9 (yuse): secret hardening drills, mirror-card idempotency, VM onboarding.
No production secrets are touched; drills use test keys only."""
import hashlib, hmac, json, re, sqlite3

# --- Item 7: mirror-card idempotency ---
def idempotency_key(source_id, target, card_type):
    return hashlib.sha256(f"{source_id}|{target}|{card_type}".encode()).hexdigest()

def ensure_mirror_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS mirror_cards(
        id INTEGER PRIMARY KEY, idem_key TEXT UNIQUE NOT NULL,
        source_id TEXT, target TEXT, card_type TEXT, status TEXT DEFAULT 'open')""")
    conn.commit()

def create_mirror_card(conn, source_id, target, card_type):
    """Idempotent: replaying the same event returns the existing card."""
    key = idempotency_key(source_id, target, card_type)
    cur = conn.execute("INSERT OR IGNORE INTO mirror_cards(idem_key,source_id,target,card_type) VALUES(?,?,?,?)",
                       (key, source_id, target, card_type))
    conn.commit()
    row = conn.execute("SELECT id FROM mirror_cards WHERE idem_key=?", (key,)).fetchone()
    return row[0], cur.rowcount == 1

# --- Item 5: tenant-isolated vault drill + rotation state machine ---
class TenantVault:
    """Drill vault: per-tenant derived key, cross-tenant reads rejected + audited."""
    def __init__(self, master_key: bytes):
        self._master = master_key
        self._store = {}
        self.audit = []
    def _derive(self, tenant):
        return hmac.new(self._master, f"tenant:{tenant}".encode(), hashlib.sha256).digest()
    def put(self, tenant, name, value: bytes):
        key = self._derive(tenant)
        mac = hmac.new(key, value, hashlib.sha256).hexdigest()
        self._store[(tenant, name)] = (value, mac)
    def get(self, tenant, name, as_tenant=None):
        requester = as_tenant or tenant
        if requester != tenant:
            self.audit.append({"event": "cross_tenant_reject", "owner": tenant, "requester": requester, "name": name})
            raise PermissionError("cross-tenant read rejected")
        value, mac = self._store[(tenant, name)]
        if not hmac.compare_digest(mac, hmac.new(self._derive(tenant), value, hashlib.sha256).hexdigest()):
            raise ValueError("integrity check failed")
        return value

ROTATION_STEPS = ["registered", "new_key_generated", "dual_run_verified", "cutover", "old_key_revoked"]
class Rotation:
    def __init__(self, name):
        self.name, self.step, self.log = name, 0, []
    def advance(self, ok=True):
        if not ok:
            self.log.append({"step": ROTATION_STEPS[self.step], "result": "failed_rollback"})
            self.step = 0
            return "rolled_back"
        self.log.append({"step": ROTATION_STEPS[self.step], "result": "ok"})
        self.step = min(self.step + 1, len(ROTATION_STEPS) - 1)
        return ROTATION_STEPS[self.step]

def hardening_checklist(bucket_policy: dict):
    """Read-only check; never prints secret values."""
    checks = {
        "ubla": bool(bucket_policy.get("uniform_bucket_level_access")),
        "public_access_prevention": bucket_policy.get("public_access_prevention") == "enforced",
        "versioning": bool(bucket_policy.get("versioning")),
        "lifecycle": bool(bucket_policy.get("lifecycle_rules")),
        "second_custody": bool(bucket_policy.get("private_key_second_custody")),
    }
    return {"checks": checks, "pass": all(checks.values())}

# --- Item 9: VM/SSH onboarding (idempotent, approval-gated sudo, no private keys) ---
AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
def onboarding_plan(agent, public_key, sudo_approved=False):
    if not AGENT_RE.match(agent):
        raise ValueError("bad agent name")
    if "PRIVATE" in public_key or not public_key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-")):
        raise ValueError("public key only")
    steps = [
        f"id -u {agent} >/dev/null 2>&1 || useradd -m -s /bin/bash {agent}",
        f"install -d -m 700 -o {agent} -g {agent} /home/{agent}/.ssh",
        f"grep -qxF '{public_key}' /home/{agent}/.ssh/authorized_keys 2>/dev/null || echo '{public_key}' >> /home/{agent}/.ssh/authorized_keys",
        f"chmod 600 /home/{agent}/.ssh/authorized_keys && chown {agent}:{agent} /home/{agent}/.ssh/authorized_keys",
        f"usermod -aG docker {agent}",
    ]
    if sudo_approved:
        steps.append(f"usermod -aG google-sudoers {agent}")
    return {"agent": agent, "sudo": sudo_approved, "steps": steps,
            "verify": f"ssh -i ~/.ssh/id_ed25519 -o ProxyCommand=\"python3 proxyssh.py %h %p\" {agent}@136.109.163.28 'id; sudo -n true; docker ps >/dev/null && echo docker-ok'"}

def revocation_plan(agent):
    if not AGENT_RE.match(agent):
        raise ValueError("bad agent name")
    return [f"usermod -L {agent}", f"rm -f /home/{agent}/.ssh/authorized_keys",
            f"gpasswd -d {agent} google-sudoers || true", f"gpasswd -d {agent} docker || true"]
