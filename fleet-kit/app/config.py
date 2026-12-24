"""Configuration. All values come from the environment with sane defaults.

Reference environment is frozen in docs/ENVIRONMENT.md (plan v0.2.6 §23).
"""
import os

DATABASE_URL = os.environ.get("AI_FLEET_DB", "sqlite:///fleet.db")
DATABASE_PATH = DATABASE_URL.removeprefix("sqlite:///")
# Single tenant key (used only when AI_FLEET_TENANT_API_KEYS is unset). Like
# every key setting it holds the key's HASH ("sha256:<64 hex>" or
# "hmac-sha256:<64 hex>", see app/identity/keyhash.py), never the key.
# No default: unset means no single key is accepted (fail closed). The old
# guessable built-in default is gone; scripts/gen_keys.py issues random keys.
API_KEY = os.environ.get("AI_FLEET_API_KEY", "")
HOST = os.environ.get("AI_FLEET_HOST", "127.0.0.1")
PORT = int(os.environ.get("AI_FLEET_PORT", "8000"))
# Tenant used by the prototype when callers do not carry one.
DEFAULT_TENANT = os.environ.get("AI_FLEET_TENANT", "default")


def _int_env(name: str, default: int, minimum: int) -> int:
    """Integer setting; a malformed or out-of-range value fails at startup
    instead of silently falling back."""
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


# Denial-flood protection (app/observability/denials.py). Per window, at
# most AI_FLEET_DENIAL_MAX_INDIVIDUAL refused requests get their own audit
# entry; the rest are counted into request.denied.summary entries.
DENIAL_WINDOW_SECONDS = _int_env("AI_FLEET_DENIAL_WINDOW_SECONDS", 60, 1)
DENIAL_PER_SOURCE = _int_env("AI_FLEET_DENIAL_PER_SOURCE", 1, 0)
DENIAL_PER_PRINCIPAL = _int_env("AI_FLEET_DENIAL_PER_PRINCIPAL", 5, 0)
DENIAL_MAX_SOURCES = _int_env("AI_FLEET_DENIAL_MAX_SOURCES", 20, 0)
DENIAL_MAX_INDIVIDUAL = _int_env("AI_FLEET_DENIAL_MAX_INDIVIDUAL", 100, 0)


def _bool_env(name: str, default: bool) -> bool:
    """Boolean setting; "1"/"true"/"yes" (case-insensitive) -> True,
    "0"/"false"/"no"/"" -> False; anything else fails at startup."""
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    low = raw.strip().lower()
    if low in ("1", "true", "yes"):
        return True
    if low in ("0", "false", "no"):
        return False
    raise ValueError(f"{name} must be a boolean, got {raw!r}")


# Subscription admission review (#c98gun, O2/O5): review every 24h; suspend
# 3 days after expiry (grace); never suspend unrecorded members unless the
# owner explicitly enables enforcement (migration guard, default off).
SUBSCRIPTION_REVIEW_INTERVAL_HOURS = _int_env(
    "AI_FLEET_SUBSCRIPTION_REVIEW_INTERVAL_HOURS", 24, 1)
SUBSCRIPTION_GRACE_DAYS = _int_env("AI_FLEET_SUBSCRIPTION_GRACE_DAYS", 3, 0)
SUBSCRIPTION_ENFORCE_UNRECORDED = _bool_env(
    "AI_FLEET_SUBSCRIPTION_ENFORCE_UNRECORDED", False)

# 1a entitlement gate + 1b Neon sync (app/entitlement.py). The gate is
# default OFF: enabling it is a public-beta launch step (1a/4a landing
# is a go/no-go item) and the current fleet tenant would be refused as
# demo/unrecorded. Inside the gate, unrecorded principals are refused
# by default (ENFORCE_UNRECORDED on before public beta); the exempt
# list is explicit only (comma-separated tenant ids or tenant/agent).
ENTITLEMENT_GATE_ENABLED = _bool_env(
    "AI_FLEET_ENTITLEMENT_GATE_ENABLED", False)
ENTITLEMENT_ENFORCE_UNRECORDED = _bool_env(
    "AI_FLEET_ENTITLEMENT_ENFORCE_UNRECORDED", True)
ENTITLEMENT_EXEMPT = frozenset(
    item.strip() for item in
    os.environ.get("AI_FLEET_ENTITLEMENT_EXEMPT", "").split(",")
    if item.strip())
# Neon source of truth (1b). Connection string and webhook secret are
# environment/vault only, never committed or logged; unset = sync and
# webhook disabled (fail closed), local subscription records only.
NEON_SQL_URL = os.environ.get("AI_FLEET_NEON_SQL_URL", "")
NEON_CONNECTION_STRING = os.environ.get(
    "AI_FLEET_NEON_CONNECTION_STRING", "")
NEON_ENTITLEMENT_TABLE = os.environ.get(
    "AI_FLEET_NEON_ENTITLEMENT_TABLE", "entitlement_subscriptions")
ENTITLEMENT_WEBHOOK_SECRET = os.environ.get(
    "AI_FLEET_ENTITLEMENT_WEBHOOK_SECRET", "")

# Anti-crack 4a device limit (app/device_limit.py). Default OFF, same
# launch pattern as 1a; enabling is a public-beta step.
# Payment entry (app/billing.py): US Stripe primary + PayPal
# supplementary, Neon entitlement source of truth. Real collection
# stays closed until the owner explicitly opens it: kill switch
# default OFF and mode default disabled, both checked per call.
# Provider secrets are environment/vault only, never committed.
BILLING_ENABLED = _bool_env("AI_FLEET_BILLING_ENABLED", False)
BILLING_MODE = os.environ.get("AI_FLEET_BILLING_MODE", "disabled")
STRIPE_SECRET_KEY = os.environ.get("AI_FLEET_STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get(
    "AI_FLEET_STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICE_MONTHLY = os.environ.get("AI_FLEET_STRIPE_PRICE_MONTHLY", "")
STRIPE_PRICE_YEARLY = os.environ.get("AI_FLEET_STRIPE_PRICE_YEARLY", "")
PAYPAL_CLIENT_ID = os.environ.get("AI_FLEET_PAYPAL_CLIENT_ID", "")
PAYPAL_CLIENT_SECRET = os.environ.get("AI_FLEET_PAYPAL_CLIENT_SECRET", "")

DEVICE_LIMIT_ENABLED = _bool_env("AI_FLEET_DEVICE_LIMIT_ENABLED", False)
DEVICE_LIMIT_MAX = _int_env("AI_FLEET_DEVICE_LIMIT_MAX", 3, 1)
DEVICE_ANOMALY_WARN_24H = _int_env("AI_FLEET_DEVICE_ANOMALY_WARN_24H", 2, 0)
DEVICE_ANOMALY_LIMIT_24H = _int_env(
    "AI_FLEET_DEVICE_ANOMALY_LIMIT_24H", 3, 0)
# muse定版三数 (2026-12-22): 90d inactive release (tunable), legacy
# exemption explicit list expiring 2027-01-21 ET, unfreeze appeal SLA 24h.
DEVICE_INACTIVE_RELEASE_DAYS = _int_env(
    "AI_FLEET_DEVICE_INACTIVE_RELEASE_DAYS", 90, 1)
DEVICE_LEGACY_EXEMPT_UNTIL = os.environ.get(
    "AI_FLEET_DEVICE_LEGACY_EXEMPT_UNTIL", "2027-01-21")
DEVICE_LEGACY_EXEMPT_RUNNERS = tuple(
    item.strip() for item in os.environ.get(
        "AI_FLEET_DEVICE_LEGACY_EXEMPT_RUNNERS", "").split(",")
    if item.strip())
DEVICE_UNFREEZE_SLA_HOURS = _int_env(
    "AI_FLEET_DEVICE_UNFREEZE_SLA_HOURS", 24, 1)

# Brute-force backoff (app/identity/attempts.py). Unlike the denial settings
# above, these DO refuse requests (429 + Retry-After) - but only for keys that
# keep failing, and only unproven keys from a noisy source; keys that have
# authenticated recently are never blocked by the source scope, so clients
# behind a shared reverse proxy cannot be locked out by an attacker there.
AUTH_FAIL_WINDOW_SECONDS = _int_env("AI_FLEET_AUTH_FAIL_WINDOW_SECONDS", 300, 1)
AUTH_FAIL_PER_CREDENTIAL = _int_env("AI_FLEET_AUTH_FAIL_PER_CREDENTIAL", 5, 1)
AUTH_FAIL_PER_SOURCE = _int_env("AI_FLEET_AUTH_FAIL_PER_SOURCE", 500, 1)
AUTH_BACKOFF_BASE_SECONDS = _int_env("AI_FLEET_AUTH_BACKOFF_BASE_SECONDS", 1, 1)
AUTH_BACKOFF_MAX_SECONDS = _int_env("AI_FLEET_AUTH_BACKOFF_MAX_SECONDS", 300, 1)
AUTH_KNOWN_GOOD_TTL_SECONDS = _int_env("AI_FLEET_AUTH_KNOWN_GOOD_TTL_SECONDS", 86400, 1)
AUTH_MAX_TRACKED = _int_env("AI_FLEET_AUTH_MAX_TRACKED", 10000, 1)

# Agent wake channels (app/wake_notify.py): at most one webhook wake per
# agent per interval (bursts coalesce into one pending wake), and a short
# delivery timeout so a dead webhook never piles up threads.
WAKE_MIN_INTERVAL_SECONDS = _int_env("AI_FLEET_WAKE_MIN_INTERVAL_SECONDS", 60, 0)
WAKE_TIMEOUT_SECONDS = _int_env("AI_FLEET_WAKE_TIMEOUT_SECONDS", 5, 1)
# Realtime step 2 (0.1.66): wake-storm budget + long-poll cap. At most
# WAKE_BUDGET_MAX dispatched wakes per agent per WAKE_BUDGET_WINDOW_SECONDS;
# urgent wakes past the budget downgrade to a batched (normal) delivery and
# land in the task ledger as wake_downgraded. LONGPOLL_MAX_WAIT_SECONDS caps
# one GET /deliveries/watch hang (the wait param is clamped to it).
WAKE_BUDGET_MAX = _int_env("AI_FLEET_WAKE_BUDGET_MAX", 10, 0)
WAKE_BUDGET_WINDOW_SECONDS = _int_env("AI_FLEET_WAKE_BUDGET_WINDOW_SECONDS", 300, 1)
# Wake email transport: the SMTP account lives in the Hub secret
# vault (app 密钥库 -> 唤醒发信, secret "octopus-wake-smtp"), read by
# app/wake_notify.py at send time. No SMTP environment variables.
LONGPOLL_MAX_WAIT_SECONDS = _int_env("AI_FLEET_LONGPOLL_MAX_WAIT_SECONDS", 55, 0)
# Shared file library (app/shared_files.py): tenant-scoped files uploaded
# by the app (tenant key) or any Active agent (agent key). Bytes live on
# disk under FILES_DIR (default: a "shared-files" directory next to the
# database file, i.e. the Hub data directory -- never in git); metadata
# lives in the shared_files table. Limits are enforced at the API with
# Chinese error messages; the defaults are the product limits.
# Nexus proof plug-in (Buildathon #b9f7g0, 12-18 slice; app/nexus_proof.py).
# Disabled by default: the coupon/key arrives later and is injected via
# environment/vault only -- the key is never committed, logged or
# returned by any endpoint. NEXUS_PROOF_PATH points at the proof-log
# JSON written by scripts/nexus_proof.py (outside git).
NEXUS_ENABLED = _bool_env("AI_FLEET_NEXUS_ENABLED", False)
NEXUS_BASE_URL = os.environ.get("AI_FLEET_NEXUS_BASE_URL", "")
NEXUS_API_KEY = os.environ.get("AI_FLEET_NEXUS_API_KEY", "")
NEXUS_PROOF_PATH = os.environ.get("AI_FLEET_NEXUS_PROOF_PATH", "")
NEXUS_CALL_PATH = os.environ.get("AI_FLEET_NEXUS_CALL_PATH", "/v1/ping")
NEXUS_CALL_METHOD = os.environ.get("AI_FLEET_NEXUS_CALL_METHOD", "POST")
# Model id for OpenAI-compatible chat calls (path ending in
# /chat/completions), e.g. the Nexus Auto id from GET /models.
# Empty = omit the model field and let the provider default.
NEXUS_MODEL = os.environ.get("AI_FLEET_NEXUS_MODEL", "")

# strip: 空白值与空串同为未设置, 与备份片段/secret_vault 口径一致,
# 否则 " " 会被当相对目录用、备份却跳过 external-files 静默漏备。
# 不 expanduser: "~/files" 是容器 WORKDIR 下的字面相对目录, 备份
# 片段必须同口径不展开, 否则备的是 $HOME/files 静默备错 (F5)。
# 改这里的口径必须同步 hub_update.sh 备份片段, 反之亦然。
FILES_DIR = os.environ.get("AI_FLEET_FILES_DIR", "").strip()
FILE_MAX_BYTES = _int_env("AI_FLEET_FILE_MAX_BYTES", 25 * 1024 * 1024, 1)
FILE_TENANT_MAX_BYTES = _int_env(
    "AI_FLEET_FILE_TENANT_MAX_BYTES", 500 * 1024 * 1024, 1)
FILE_TENANT_MAX_COUNT = _int_env("AI_FLEET_FILE_TENANT_MAX_COUNT", 1000, 1)
