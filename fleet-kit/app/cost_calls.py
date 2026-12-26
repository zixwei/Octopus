"""Per-call cost ledger: pure logic, no DB / no budget interception.

Task #a23igb (wuse conditions D1-D4 folded in). Tree-out implementation
piece; landing in the repo is a separate step (exact-head review).

Design rules, all enforced here rather than by convention:

* One row per attempt. A logical call that retries / switches model
  produces one row per attempt; attempt 1's ``call_id`` is the root,
  later attempts carry a fresh ``call_id`` and
  ``parent_call_id == <root call_id>`` with ``attempt_index`` >= 2.
* ``call_id`` is the unique idempotency key. Re-recording the same
  ``call_id`` never creates a second row and never double-counts:
    - same source again      -> duplicate, first row kept;
    - self_reported then hub_metered -> hub row replaces (upgrade);
    - hub_metered then self_reported -> self row dropped (hub wins).
* Units are separate columns and are never mixed or converted:
  tokens_in / tokens_out / points / usd / gpu_hours. Unknown usage is
  ``None`` (NULL), never 0; a measured 0 stays 0 and is distinct.
  No function in this module sums across units or converts between
  them (points are not dollars, GPU hours are not tokens).
* USD is either provider-reported, or computed from a versioned price
  table whose version + source are stored on the row. Unknown price
  -> usd is None. Prices are never estimated.
* Legacy cents rows (existing cost_ledger.py shape: amount_cents +
  usage_amount/usage_unit, tiers hub_measured/self_reported/
  subscription) are presented in their own legacy bucket, never added
  into the new USD total. A legacy row linked to a call_id that also
  has a new row is excluded from presented totals (superseded) so the
  same spend is not counted twice.
* GPU hours must carry a source and an association method
  (direct_call / job_id / allocated_by_time) plus the job id when the
  association is by job. Unattributed GPU hours are refused.
* Coverage denominator is pinned: Hub adapter call-log attempt rows
  in the window (each attempt, including failed ones, is one
  denominator unit). Coverage is reported at attempt level (primary)
  and logical-call level (secondary). If the denominator source is
  absent or declared incomplete, coverage is "unknown" and no
  percentage is produced. Below 50% the result is labelled
  low-coverage and carries concrete backfill actions.
* Reconciliation: three views (by task / by agent / by model), each
  per unit, compared against the call log per unit on both row count
  and total. Any non-zero difference means NOT reconciled; there is
  no tolerance. Windows are America/New_York; the first reconciliation
  is a 24h window, then a Monday-to-Monday ET week. Rows recorded
  after the late cutoff are listed as late and excluded from that
  window's reconciliation; unreconciled windows stay open with a
  written disposition, never silently closed.
* ``occurred_at`` is the attempt start time and decides the window;
  ``recorded_at`` is when the ledger row was written and decides
  lateness. Attempts of one logical call may fall in different
  windows; each attempt reconciles in its own window. The week
  window is authoritative for weekly acceptance; the 24h window is
  an early check and its late cutoff differs, so day sums need not
  add up to the week sum.
* No budget interception, no billing-account changes: this module
  only records and reports facts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

SOURCES = ("hub_metered", "self_reported")
# Existing ledger tier name for the same thing (cost_ledger.py).
SOURCE_ALIASES = {"hub_measured": "hub_metered"}
UNITS = ("tokens_in", "tokens_out", "points", "usd", "gpu_hours")
GPU_ASSOCIATIONS = ("direct_call", "job_id", "allocated_by_time")
USD_SOURCES = ("provider_reported", "price_table")

# Pinned coverage denominator (D2): Hub adapter call-log attempt rows.
COVERAGE_DENOMINATOR_SOURCE = "hub_adapter_call_log_attempts"
COVERAGE_LOW_THRESHOLD = 0.50
LOW_COVERAGE_ACTIONS = (
    "backfill: agents re-report missing attempts from their own call receipts (self_reported)",
    "expand: route the uncovered call paths through the Hub adapter so they are hub_metered",
    "label: views keep the low-coverage label until coverage >= 50% or muse accepts low coverage in writing",
)

# Late-arrival cutoff after window end (D3), then the window is frozen
# for reconciliation; later rows land in the next window's late list.
LATE_CUTOFF_AFTER_WINDOW = timedelta(hours=48)


class CostCallError(ValueError):
    pass


def _check_amount(name, value, *, integer=False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CostCallError(f"{name} must be a number or None")
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise CostCallError(f"{name} must be finite")
    if value < 0:
        raise CostCallError(f"{name} must not be negative")
    if integer and not isinstance(value, int):
        # Strict: float tokens (even 100.0) never coerce (B5).
        raise CostCallError(f"{name} must be a strict integer")
    return value


def _check_ts(name, value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise CostCallError(f"{name} must be a timezone-aware datetime")
    return value


@dataclass(frozen=True)
class PriceEntry:
    """One model's USD price. Version + source travel with every row
    priced from it; a model with no entry has unknown price."""

    model: str
    usd_per_1m_tokens_in: float | None
    usd_per_1m_tokens_out: float | None
    price_table_version: str
    price_source: str  # e.g. vendor pricing page URL / contract id

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in
                   (self.model, self.price_table_version, self.price_source)):
            raise CostCallError(
                "price entry needs non-empty model, version and source")
        _check_amount("usd_per_1m_tokens_in", self.usd_per_1m_tokens_in)
        _check_amount("usd_per_1m_tokens_out", self.usd_per_1m_tokens_out)


def price_usd(entry: PriceEntry | None, tokens_in, tokens_out):
    """USD from the price table, or None when price/tokens unknown.

    Never estimates: missing entry, missing rate, or missing token
    count on a priced side all yield None. Malformed inputs (bool /
    float / negative tokens, bogus rates, non-PriceEntry entry) are
    rejected, never computed (B5).
    """
    for name, tokens in (("tokens_in", tokens_in),
                         ("tokens_out", tokens_out)):
        _check_amount(name, tokens, integer=True)
    if entry is None:
        return None
    if not isinstance(entry, PriceEntry):
        raise CostCallError("price entry must be a PriceEntry or None")
    _check_amount("usd_per_1m_tokens_in", entry.usd_per_1m_tokens_in)
    _check_amount("usd_per_1m_tokens_out", entry.usd_per_1m_tokens_out)
    total = 0.0
    priced_any = False
    for tokens, rate in (
        (tokens_in, entry.usd_per_1m_tokens_in),
        (tokens_out, entry.usd_per_1m_tokens_out),
    ):
        if tokens is None:
            if rate is not None:
                return None  # a priced side is unmeasured: unknown total
            continue
        if rate is None:
            return None  # usage on an unpriced side: unknown total
        total += tokens * rate / 1_000_000
        priced_any = True
    return total if priced_any else None


@dataclass(frozen=True)
class CallRow:
    call_id: str
    agent_id: str
    task_id: str | None
    model: str
    occurred_at: datetime
    recorded_at: datetime
    source: str  # hub_metered | self_reported
    parent_call_id: str | None = None
    attempt_index: int = 1
    tokens_in: int | None = None
    tokens_out: int | None = None
    points: float | None = None
    usd: float | None = None
    gpu_hours: float | None = None
    usd_source: str | None = None  # provider_reported | price_table
    price_table_version: str | None = None
    price_source: str | None = None
    gpu_source: str | None = None  # e.g. hub_metered / provider_reported
    gpu_association: str | None = None  # direct_call|job_id|allocated_by_time
    gpu_job_id: str | None = None
    gpu_allocation_share: float | None = None  # required if allocated
    status: str = "ok"  # ok | failed (failed attempts still one row)

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in
                   (self.call_id, self.agent_id, self.model)):
            raise CostCallError("call_id/agent_id/model are required strings")
        for name in ("task_id", "parent_call_id", "gpu_job_id",
                     "gpu_source", "price_table_version", "price_source"):
            v = getattr(self, name)
            if v is not None and not (isinstance(v, str) and v.strip()):
                raise CostCallError(f"{name} must be a non-empty string or None")
        if self.status not in ("ok", "failed"):
            raise CostCallError("status must be ok or failed")
        if isinstance(self.attempt_index, bool) \
                or not isinstance(self.attempt_index, int):
            raise CostCallError("attempt_index must be a strict integer")
        source = SOURCE_ALIASES.get(self.source, self.source)
        if source not in SOURCES:
            raise CostCallError(f"source must be one of {SOURCES}")
        object.__setattr__(self, "source", source)
        if self.attempt_index < 1:
            raise CostCallError("attempt_index starts at 1")
        if self.attempt_index == 1 and self.parent_call_id is not None:
            raise CostCallError("attempt 1 is the root: parent_call_id must be None")
        if self.attempt_index > 1 and not self.parent_call_id:
            raise CostCallError("attempt >1 must carry parent_call_id (root call_id)")
        if self.parent_call_id == self.call_id:
            raise CostCallError("parent_call_id must not equal call_id")
        _check_ts("occurred_at", self.occurred_at)
        _check_ts("recorded_at", self.recorded_at)
        object.__setattr__(self, "tokens_in",
                           _check_amount("tokens_in", self.tokens_in, integer=True))
        object.__setattr__(self, "tokens_out",
                           _check_amount("tokens_out", self.tokens_out, integer=True))
        for unit in ("points", "usd", "gpu_hours"):
            object.__setattr__(self, unit, _check_amount(unit, getattr(self, unit)))
        # Metadata coherence (B5): source/association/job/share fields
        # must agree with each other whether or not the amount is
        # present. Orphan or bogus metadata never constructs.
        if self.usd_source is not None and self.usd_source not in USD_SOURCES:
            raise CostCallError(f"usd_source must be one of {USD_SOURCES}")
        if (self.usd is None) != (self.usd_source is None):
            raise CostCallError(
                "usd and usd_source must be present together or both None")
        if self.usd_source == "price_table":
            if not (self.price_table_version and self.price_source):
                raise CostCallError(
                    "price_table usd requires price_table_version and price_source")
        elif self.price_table_version is not None \
                or self.price_source is not None:
            raise CostCallError(
                "price_table_version/price_source only valid with "
                "usd_source=price_table")
        if self.gpu_association is not None \
                and self.gpu_association not in GPU_ASSOCIATIONS:
            raise CostCallError(
                f"gpu_association must be one of {GPU_ASSOCIATIONS}")
        if self.gpu_hours is not None:
            if not self.gpu_source:
                raise CostCallError("gpu_hours present requires gpu_source")
            if self.gpu_association is None:
                raise CostCallError(
                    f"gpu_association must be one of {GPU_ASSOCIATIONS}")
        if self.gpu_association in ("job_id", "allocated_by_time") \
                and not self.gpu_job_id:
            raise CostCallError(
                f"gpu_association={self.gpu_association} requires "
                "gpu_job_id (allocations without a job cannot be "
                "checked for double counting)")
        if self.gpu_job_id is not None and self.gpu_association not in (
                "job_id", "allocated_by_time"):
            raise CostCallError(
                "gpu_job_id only valid with gpu_association="
                "job_id|allocated_by_time")
        if self.gpu_association == "allocated_by_time":
            share = self.gpu_allocation_share
            if share is None or isinstance(share, bool) \
                    or not isinstance(share, (int, float)) \
                    or not math.isfinite(share) or not (0 < share <= 1):
                raise CostCallError(
                    "allocated_by_time requires gpu_allocation_share "
                    "in (0, 1]; shares for one gpu_job_id must sum "
                    "to <= 1 (checked by validate_gpu_allocations)")
        # A share is meaningful only for allocated_by_time, and is
        # range-checked whenever present -- job_id/direct rows must
        # not smuggle share=5 past validation (B5).
        if self.gpu_allocation_share is not None:
            share = self.gpu_allocation_share
            if isinstance(share, bool) \
                    or not isinstance(share, (int, float)) \
                    or not math.isfinite(share) or not (0 < share <= 1):
                raise CostCallError(
                    "gpu_allocation_share must be in (0, 1] when present")
            if self.gpu_association != "allocated_by_time":
                raise CostCallError(
                    "gpu_allocation_share is only valid with "
                    "gpu_association=allocated_by_time")
        if self.gpu_source is not None and self.gpu_hours is None \
                and self.gpu_association is None:
            raise CostCallError(
                "gpu_source without gpu_hours/gpu_association is "
                "orphan metadata")

    @property
    def root_call_id(self):
        return self.parent_call_id or self.call_id

    def unit_value(self, unit):
        return getattr(self, unit)


def priced_row(row: CallRow, entry: PriceEntry | None) -> CallRow:
    """Return row with usd filled from the price table when possible.

    Provider-reported USD is kept as-is. Unknown price leaves usd=None.
    """
    if not isinstance(row, CallRow):
        raise CostCallError("priced_row requires a CallRow")
    if entry is not None and not isinstance(entry, PriceEntry):
        raise CostCallError("price entry must be a PriceEntry or None")
    if row.usd is not None:
        return row
    if entry is not None and entry.model != row.model:
        return row  # another model's price is not this row's price: unknown
    usd = price_usd(entry, row.tokens_in, row.tokens_out)
    if usd is None:
        return row
    return replace(row, usd=usd, usd_source="price_table",
                   price_table_version=entry.price_table_version,
                   price_source=entry.price_source)


@dataclass
class RecordResult:
    outcome: str  # inserted | duplicate | upgraded_to_hub | dropped_self_after_hub
    row: CallRow  # the row that stands in the ledger


class CostCallLedger:
    """In-memory reference implementation of the dedup rules.

    A DB landing must enforce the same contract with a UNIQUE index on
    call_id and the hub-over-self precedence in the upsert.
    """

    def __init__(self):
        self._rows: dict[str, CallRow] = {}

    def record(self, row: CallRow) -> RecordResult:
        if not isinstance(row, CallRow):
            raise CostCallError("ledger records CallRow only")
        existing = self._rows.get(row.call_id)
        if existing is None:
            self._rows[row.call_id] = row
            return RecordResult("inserted", row)
        if existing.source == "self_reported" and row.source == "hub_metered":
            # Hub wins on every field it measured; fields hub left
            # unknown (None) keep the self-reported value instead of
            # being silently dropped (e.g. GPU source/job, price
            # version). call_id is per-attempt, so hub and self rows
            # with one call_id are the same attempt, never two.
            merged = row
            fill = {}
            for name in ("task_id",) + UNITS + (
                    "usd_source", "price_table_version", "price_source",
                    "gpu_source", "gpu_association", "gpu_job_id",
                    "gpu_allocation_share"):
                if getattr(row, name) is None and getattr(existing, name) is not None:
                    fill[name] = getattr(existing, name)
            if fill:
                merged = replace(row, **fill)
            self._rows[row.call_id] = merged
            return RecordResult("upgraded_to_hub", merged)
        if existing.source == "hub_metered" and row.source == "self_reported":
            return RecordResult("dropped_self_after_hub", existing)
        return RecordResult("duplicate", existing)

    def rows(self):
        return sorted(self._rows.values(),
                      key=lambda r: (r.occurred_at, r.call_id))

    def __len__(self):
        return len(self._rows)


# ---------------------------------------------------------------- views

def _empty_unit_totals():
    # count = rows where the unit is measured (not None); total = sum
    # of measured values. A unit with no measured rows reports
    # count 0 / total None ("no data"), never a fake 0 total.
    return {unit: {"count": 0, "total": None} for unit in UNITS}


def _add_row(totals, row: CallRow):
    for unit in UNITS:
        value = row.unit_value(unit)
        if value is None:
            continue
        cell = totals[unit]
        cell["count"] += 1
        cell["total"] = value if cell["total"] is None else cell["total"] + value


def _duplicate_ids(rows):
    seen, dup = set(), []
    for r in rows:
        if r.call_id in seen and r.call_id not in dup:
            dup.append(r.call_id)
        seen.add(r.call_id)
    return tuple(sorted(dup))


def _validate_call_rows(rows, name):
    """List of CallRow or raise; duplicate call_ids never silently
    double-count in totals/views (B5)."""
    if isinstance(rows, (str, bytes)) or rows is None:
        raise CostCallError(f"{name} must be an iterable of CallRow")
    try:
        rows = list(rows)
    except TypeError:
        raise CostCallError(f"{name} must be an iterable of CallRow")
    if not all(isinstance(r, CallRow) for r in rows):
        raise CostCallError(f"{name} must contain CallRow only")
    dup = _duplicate_ids(rows)
    if dup:
        raise CostCallError(f"{name} has duplicate call_ids: {list(dup)}")
    return rows


def _three_views_rows(rows):
    """By task / by agent / by model, per unit, never cross-unit."""
    views = {"by_task": {}, "by_agent": {}, "by_model": {}}
    keys = {"by_task": lambda r: r.task_id or "(no task)",
            "by_agent": lambda r: r.agent_id,
            "by_model": lambda r: r.model}
    for name, key_fn in keys.items():
        for row in rows:
            bucket = views[name].setdefault(key_fn(row), _empty_unit_totals())
            _add_row(bucket, row)
    return views


def _unit_totals_rows(rows):
    totals = _empty_unit_totals()
    for row in rows:
        _add_row(totals, row)
    return totals


def three_views(rows):
    return _three_views_rows(_validate_call_rows(rows, "rows"))


def unit_totals(rows):
    return _unit_totals_rows(_validate_call_rows(rows, "rows"))


# ------------------------------------------------------------- coverage

@dataclass
class Coverage:
    status: str  # known | unknown | low
    denominator_source: str = COVERAGE_DENOMINATOR_SOURCE
    basis: str = "attempt"  # primary basis; call-level also reported
    ledger_attempts: int = 0
    log_attempts: int | None = None
    attempt_coverage: float | None = None
    ledger_calls: int = 0
    log_calls: int | None = None
    call_coverage: float | None = None
    label: str = ""
    actions: tuple = ()
    ledger_only_attempts: int = 0  # in ledger, absent from pinned log
    log_only_attempts: int = 0     # in log, absent from ledger
    duplicate_ledger_ids: tuple = ()  # B5: never silently deduped
    duplicate_log_ids: tuple = ()
    invalid_reason: str = ""


def coverage(ledger_rows, call_log_rows, *, denominator_complete=True):
    """Coverage of the ledger against the pinned denominator.

    Denominator: Hub adapter call-log attempt rows in the window
    (``call_log_rows``), each attempt incl. failures = 1. Numerator:
    ledger attempt rows whose call_id appears in the log. Hub-external
    calls are not in this denominator; they are unknown, not zero, and
    are never claimed as covered.

    ``call_log_rows=None`` or ``denominator_complete=False`` means the
    denominator is not knowable: status unknown, no percentage.
    Duplicate call_ids on either side (B5) or malformed rows (B6)
    yield status "invalid" with the duplicates named and no
    percentage -- duplicates are never silently collapsed.
    """
    def _invalid(reason, dup_ledger=(), dup_log=()):
        return Coverage(
            status="invalid",
            duplicate_ledger_ids=tuple(dup_ledger),
            duplicate_log_ids=tuple(dup_log),
            invalid_reason=reason,
            label=f"coverage invalid: {reason}",
            actions=LOW_COVERAGE_ACTIONS)
    if not isinstance(denominator_complete, bool):
        return _invalid("denominator_complete must be bool")
    try:
        ledger = _validate_call_rows(ledger_rows, "ledger_rows")
    except CostCallError as exc:
        dup = ()
        if isinstance(ledger_rows, (list, tuple)) and all(
                isinstance(r, CallRow) for r in ledger_rows):
            dup = _duplicate_ids(list(ledger_rows))
        return _invalid(str(exc), dup_ledger=dup)
    ledger_ids = {r.call_id for r in ledger}
    ledger_roots = {r.root_call_id for r in ledger}
    if call_log_rows is None or not denominator_complete:
        return Coverage(
            status="unknown",
            ledger_attempts=len(ledger_ids),
            ledger_calls=len(ledger_roots),
            label="coverage unknown: denominator source unavailable/incomplete",
            actions=LOW_COVERAGE_ACTIONS,
        )
    try:
        log = _validate_call_rows(call_log_rows, "call_log_rows")
    except CostCallError as exc:
        dup = ()
        if isinstance(call_log_rows, (list, tuple)) and all(
                isinstance(r, CallRow) for r in call_log_rows):
            dup = _duplicate_ids(list(call_log_rows))
        return _invalid(str(exc), dup_log=dup)
    log_ids = {r.call_id for r in log}
    log_roots = {r.root_call_id for r in log}
    matched_attempts = len(ledger_ids & log_ids)
    matched_calls = len(ledger_roots & log_roots)
    attempt_cov = (matched_attempts / len(log_ids)) if log_ids else None
    call_cov = (matched_calls / len(log_roots)) if log_roots else None
    if attempt_cov is None:
        return Coverage(
            status="unknown", ledger_attempts=matched_attempts, log_attempts=0,
            ledger_calls=matched_calls, log_calls=0,
            label="coverage unknown: empty call log in window",
            actions=LOW_COVERAGE_ACTIONS)
    low = attempt_cov < COVERAGE_LOW_THRESHOLD
    return Coverage(
        status="low" if low else "known",
        ledger_attempts=matched_attempts, log_attempts=len(log_ids),
        attempt_coverage=attempt_cov,
        ledger_calls=matched_calls, log_calls=len(log_roots),
        call_coverage=call_cov,
        ledger_only_attempts=len(ledger_ids - log_ids),
        log_only_attempts=len(log_ids - ledger_ids),
        label=(f"LOW COVERAGE {attempt_cov:.1%} (<50%, attempt basis)"
               if low else f"coverage {attempt_cov:.1%} (attempt basis)"),
        actions=LOW_COVERAGE_ACTIONS if low else (),
    )


# ---------------------------------------------------------- reconciliation

@dataclass(frozen=True)
class Window:
    start: datetime  # inclusive, ET
    end: datetime    # exclusive, ET
    kind: str        # "24h" | "week"

    def __post_init__(self):
        for name in ("start", "end"):
            _check_ts(name, getattr(self, name))
        if self.end <= self.start:
            raise CostCallError("window end must be after start")
        if self.kind not in ("24h", "week"):
            raise CostCallError('window kind must be "24h" or "week"')

    @property
    def late_cutoff(self):
        return self.end + LATE_CUTOFF_AFTER_WINDOW

    def contains(self, row: CallRow):
        return self.start <= row.occurred_at < self.end


def _check_day(day_et):
    from datetime import date as _date
    if isinstance(day_et, datetime) or not isinstance(day_et, _date):
        raise CostCallError("day must be a datetime.date (ET calendar day)")
    return day_et


def day_window(day_et) -> Window:
    """First reconciliation step: one ET calendar day (24h)."""
    start = datetime.combine(_check_day(day_et), time.min, tzinfo=ET)
    return Window(start, start + timedelta(days=1), "24h")


def week_window(any_day_et) -> Window:
    """Monday 00:00 ET to next Monday 00:00 ET (exclusive)."""
    any_day_et = _check_day(any_day_et)
    monday = any_day_et - timedelta(days=any_day_et.weekday())
    start = datetime.combine(monday, time.min, tzinfo=ET)
    return Window(start, start + timedelta(days=7), "week")


@dataclass
class Reconciliation:
    window: Window
    reconciled: bool
    per_unit: dict  # unit -> {ledger_count, log_count, count_diff,
    #                          ledger_total, log_total, total_diff,
    #                          ledger_unknown, log_unknown, not_applicable}
    views: dict
    coverage: Coverage
    late_rows: list = field(default_factory=list)
    disposition: str = ""
    unknown_units: tuple = ()  # units with NULLs: not reconciled (B3)
    identity_match: bool = False  # same call_id set both sides, no dups
    duplicate_ledger_ids: tuple = ()
    duplicate_log_ids: tuple = ()
    invalid_reason: str = ""  # malformed input: fail-closed verdict (B6)


def _diff(a, b):
    if a is None and b is None:
        return 0
    if a is None or b is None:
        return None  # one side has no data: not equal, not zero-diff
    diff = a - b
    # Only float representation error is forgiven; any real
    # difference, however small in money/points, is not reconciled.
    return 0 if abs(diff) <= 1e-9 else diff


def reconcile(ledger_rows, call_log_rows, window: Window,
              *, denominator_complete=True,
              not_applicable_units=()) -> Reconciliation:
    """Reconcile ledger vs call log in ``window``, per unit.

    Rows occurred in-window but recorded after the late cutoff are
    excluded and listed late; they are reconciled in the next window
    or by explicit backfill, never silently dropped. Any count or
    total difference != 0 (or a one-sided missing total) means the
    window is NOT reconciled and stays open with the disposition
    below. Run the 24h window first; only then the week window.

    Unknown is not reconciled (B3): a unit with any NULL on either
    side cannot PASS on an equal measured subset, and an all-NULL
    unit has no total to compare. The only escape is declaring the
    unit not applicable to this window (``not_applicable_units``,
    recorded per unit); measured values in a declared-NA unit are a
    contradiction and also block reconciliation. Identity must match
    too: the same call_id set on both sides, no duplicates, and a
    non-empty log -- equal totals from different rows, or an empty
    window, never reconcile.
    """
    # B6 validation layer: malformed input is a not-reconciled
    # verdict with invalid_reason, never a crash.
    def _invalid(reason, dup_ledger=(), dup_log=()):
        per_unit = {unit: {"ledger_count": 0, "log_count": 0,
                           "count_diff": None, "ledger_total": None,
                           "log_total": None, "total_diff": None,
                           "ledger_unknown": 0, "log_unknown": 0,
                           "not_applicable": False}
                    for unit in UNITS}
        return Reconciliation(
            window=window, reconciled=False, per_unit=per_unit,
            views=_three_views_rows([]),
            coverage=Coverage(status="invalid", invalid_reason=reason,
                              duplicate_ledger_ids=tuple(dup_ledger),
                              duplicate_log_ids=tuple(dup_log),
                              label=f"coverage invalid: {reason}",
                              actions=LOW_COVERAGE_ACTIONS),
            disposition=("NOT reconciled: invalid input "
                         f"({reason}); window stays open"),
            unknown_units=tuple(UNITS), identity_match=False,
            duplicate_ledger_ids=tuple(dup_ledger),
            duplicate_log_ids=tuple(dup_log), invalid_reason=reason)
    if not isinstance(window, Window):
        return _invalid("window must be a Window")
    if not isinstance(denominator_complete, bool):
        return _invalid("denominator_complete must be bool")
    if isinstance(not_applicable_units, (str, bytes)):
        return _invalid("not_applicable_units must be an iterable of units")
    try:
        na_list = list(not_applicable_units or ())
    except TypeError:
        return _invalid("not_applicable_units must be an iterable of units")
    if not all(isinstance(u, str) for u in na_list) \
            or len(set(na_list)) != len(na_list):
        return _invalid("not_applicable_units must be unique unit strings")
    na_units = frozenset(na_list)
    if not na_units <= frozenset(UNITS):
        return _invalid(
            f"not_applicable_units must be a subset of {UNITS}")
    def _rows_or_invalid(rows, name):
        if isinstance(rows, (str, bytes)) or rows is None:
            return None, f"{name} must be an iterable of CallRow", ()
        try:
            rows = list(rows)
        except TypeError:
            return None, f"{name} must be an iterable of CallRow", ()
        if not all(isinstance(r, CallRow) for r in rows):
            return None, f"{name} must contain CallRow only", ()
        return rows, "", _duplicate_ids(rows)
    ledger_all, err, dup_ledger = _rows_or_invalid(ledger_rows, "ledger_rows")
    if err:
        return _invalid(err)
    if call_log_rows is None:
        log_all, dup_log = [], ()
    else:
        log_all, err, dup_log = _rows_or_invalid(call_log_rows,
                                                 "call_log_rows")
        if err:
            return _invalid(err, dup_ledger=dup_ledger)
    in_window = [r for r in ledger_all if window.contains(r)]
    late = [r for r in in_window if r.recorded_at > window.late_cutoff]
    counted = [r for r in in_window if r.recorded_at <= window.late_cutoff]
    log_in = [r for r in log_all if window.contains(r)]
    dup_ledger = _duplicate_ids(counted)
    dup_log = _duplicate_ids(log_in)

    ledger_totals = _unit_totals_rows(counted)
    log_totals = _unit_totals_rows(log_in)
    ledger_ids = [r.call_id for r in counted]
    log_ids = [r.call_id for r in log_in]
    identity_match = bool(log_ids) \
        and len(ledger_ids) == len(set(ledger_ids)) \
        and len(log_ids) == len(set(log_ids)) \
        and set(ledger_ids) == set(log_ids)
    per_unit = {}
    unknown_units = []
    reconciled = call_log_rows is not None and denominator_complete \
        and identity_match
    for unit in UNITS:
        lt, gt = ledger_totals[unit], log_totals[unit]
        count_diff = lt["count"] - gt["count"]
        total_diff = _diff(lt["total"], gt["total"])
        per_unit[unit] = {
            "ledger_count": lt["count"], "log_count": gt["count"],
            "count_diff": count_diff,
            "ledger_total": lt["total"], "log_total": gt["total"],
            "total_diff": total_diff,
            # Unknown (NULL) rows are counted separately so an equal
            # total built on unknowns cannot masquerade as measured.
            "ledger_unknown": len(counted) - lt["count"],
            "log_unknown": len(log_in) - gt["count"],
            "not_applicable": unit in na_units,
        }
        if unit in na_units:
            if lt["count"] or gt["count"]:
                reconciled = False  # measured values in an NA unit
            continue
        if per_unit[unit]["ledger_unknown"] or per_unit[unit]["log_unknown"]:
            unknown_units.append(unit)
            reconciled = False  # unknown != 0, unknown != reconciled
        if count_diff != 0 or total_diff != 0:
            reconciled = False
    cov = coverage(counted, log_in if call_log_rows is not None else None,
                   denominator_complete=denominator_complete)
    if dup_ledger or dup_log:
        reconciled = False
    if reconciled:
        disposition = ("reconciled: identity match, all applicable units "
                       "fully measured, count+total diff 0"
                       + (f"; NA units declared: {sorted(na_units)}"
                          if na_units else ""))
    else:
        disposition = (
            "NOT reconciled: window stays open; owner lists per-unit diffs, "
            "backfills missing attempts or corrects the log, re-runs this "
            "window; late rows roll to the next window's late list; "
            "a frozen window is never mutated by backfill -- backfill "
            "produces a revised reconciliation, labelled as such; "
            "no view from this window may be reported as final")
    return Reconciliation(window=window, reconciled=reconciled,
                          per_unit=per_unit, views=_three_views_rows(counted),
                          coverage=cov, late_rows=late,
                          disposition=disposition,
                          unknown_units=tuple(unknown_units),
                          identity_match=identity_match,
                          duplicate_ledger_ids=dup_ledger,
                          duplicate_log_ids=dup_log)


# ---------------------------------------------------------------- legacy

@dataclass(frozen=True)
class LegacyRow:
    """Existing cost_ledger.py row shape (cents + usage_amount/unit)."""

    entry_id: str
    agent_id: str | None
    task_id: str | None
    tier: str  # hub_measured | self_reported | subscription
    amount_cents: int
    usage_amount: float | None = None
    usage_unit: str = ""  # token | 积分 | 美元
    call_id: str | None = None  # link to a new CallRow when known

    def __post_init__(self):
        if not (isinstance(self.entry_id, str) and self.entry_id.strip()):
            raise CostCallError("legacy entry_id is required")
        for name in ("agent_id", "task_id", "call_id"):
            v = getattr(self, name)
            if v is not None and not (isinstance(v, str) and v.strip()):
                raise CostCallError(f"{name} must be a non-empty string or None")
        if self.tier not in ("hub_measured", "self_reported", "subscription"):
            raise CostCallError(f"unknown legacy tier {self.tier!r}")
        if isinstance(self.amount_cents, bool) \
                or not isinstance(self.amount_cents, int) \
                or self.amount_cents < 0:
            raise CostCallError("amount_cents must be a strict int >= 0")
        _check_amount("usage_amount", self.usage_amount)
        if self.usage_unit not in ("", "token", "tokens", "积分", "美元", "usd"):
            raise CostCallError(f"unknown legacy usage_unit {self.usage_unit!r}")
        if (self.usage_amount is None) != (self.usage_unit == ""):
            raise CostCallError(
                "usage_amount and usage_unit must be present together")


def present_legacy(legacy_rows, new_rows):
    """Legacy presentation that cannot double-count new USD rows.

    Legacy cents stay in their own bucket (never converted into, or
    added to, the new USD total). A legacy row whose call_id already
    has a new row is superseded: excluded from presented totals and
    listed, so the same spend appears exactly once. Duplicate legacy
    ``entry_id`` rows (B5) are explicitly flagged in
    ``duplicate_entry_ids``/``duplicates`` and counted once (first
    occurrence stands); duplicate new call_ids are likewise flagged
    and first occurrence stands for supersession checks.
    """
    if isinstance(legacy_rows, (str, bytes)) or legacy_rows is None:
        raise CostCallError("legacy_rows must be an iterable of LegacyRow")
    try:
        legacy_rows = list(legacy_rows)
    except TypeError:
        raise CostCallError("legacy_rows must be an iterable of LegacyRow")
    if not all(isinstance(r, LegacyRow) for r in legacy_rows):
        raise CostCallError("legacy_rows must contain LegacyRow only")
    if isinstance(new_rows, (str, bytes)) or new_rows is None:
        raise CostCallError("new_rows must be an iterable of CallRow")
    try:
        new_rows = list(new_rows)
    except TypeError:
        raise CostCallError("new_rows must be an iterable of CallRow")
    if not all(isinstance(r, CallRow) for r in new_rows):
        raise CostCallError("new_rows must contain CallRow only")
    duplicate_new_call_ids = _duplicate_ids(new_rows)
    new_by_id = {}
    for r in new_rows:
        new_by_id.setdefault(r.call_id, r)
    new_call_ids = set(new_by_id)
    seen_entries, duplicates, duplicate_entry_ids = set(), [], []
    presented, superseded = [], []
    for row in legacy_rows:
        if row.entry_id in seen_entries:
            duplicates.append(row)
            if row.entry_id not in duplicate_entry_ids:
                duplicate_entry_ids.append(row.entry_id)
            continue
        seen_entries.add(row.entry_id)
        if row.call_id and row.call_id in new_call_ids:
            superseded.append(row)
        else:
            presented.append(row)
    by_tier = {}
    for row in presented:
        cell = by_tier.setdefault(row.tier, {"count": 0, "amount_cents": 0})
        cell["count"] += 1
        cell["amount_cents"] += row.amount_cents
    superseded_without_usd = [
        r for r in superseded if new_by_id[r.call_id].usd is None]
    return {
        "legacy_by_tier": by_tier,          # cents, kept separate
        "presented_count": len(presented),
        "superseded": superseded,           # excluded: new row covers them
        "duplicates": duplicates,           # excluded: entry_id repeats
        "duplicate_entry_ids": duplicate_entry_ids,
        "duplicate_new_call_ids": list(duplicate_new_call_ids),
        # Warning: legacy held the only amount and the new row's USD
        # is unknown; the spend must not silently become unknown.
        "superseded_without_usd": superseded_without_usd,
        "note": "legacy cents are not added to new USD totals",
    }


def validate_gpu_allocations(rows):
    """Allocated GPU shares per job must sum to <= 1 (no double
    counting one GPU hour across overlapping attempts).

    Allocated rows without a gpu_job_id, or with a missing/invalid
    share, are violations keyed "<missing gpu_job_id>" /
    "<invalid share: job>" -- never silently skipped (B5).
    """
    shares = {}
    violations = {}
    if isinstance(rows, (str, bytes)) or rows is None:
        return {"<malformed rows>": 1.0}
    try:
        rows = list(rows)
    except TypeError:
        return {"<malformed rows>": 1.0}
    for r in rows:
        if not hasattr(r, "gpu_association"):
            violations["<malformed row>"] = \
                violations.get("<malformed row>", 0.0) + 1.0
            continue
        if r.gpu_association != "allocated_by_time":
            continue
        share = getattr(r, "gpu_allocation_share", None)
        if not getattr(r, "gpu_job_id", None):
            key = "<missing gpu_job_id>"
            violations[key] = violations.get(key, 0.0) + \
                (share if isinstance(share, (int, float))
                 and not isinstance(share, bool) else 0.0)
            continue
        if share is None or isinstance(share, bool) \
                or not isinstance(share, (int, float)) \
                or not math.isfinite(share) or not (0 < share <= 1):
            key = f"<invalid share: {r.gpu_job_id}>"
            violations[key] = violations.get(key, 0.0) + 1.0
            continue
        shares[r.gpu_job_id] = shares.get(r.gpu_job_id, 0.0) + share
    violations.update({job: total for job, total in shares.items()
                       if total > 1 + 1e-9})
    return violations
