"""#e4rha2 health alert grading/dedup/mapping skeleton. Times are epoch seconds (float)."""
import threading

WINDOW = 30 * 60
ESCALATE_AFTER = 2 * 3600
IMMEDIATE_CLASSES = {"security", "data_loss", "service_down"}  # formal names TBD by muse
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
CHANNELS = {"critical": ["page", "chat"], "warning": ["chat"], "info": ["log"]}


class AlertEngine:
    def __init__(self, db_fail_threshold=3, db_ok_threshold=2):
        self._lock = threading.Lock()
        self._cycles = {}  # cause -> dict
        self._seq = 0
        self.db_fail_threshold = db_fail_threshold
        self.db_ok_threshold = db_ok_threshold
        self._db_fail = 0
        self._db_ok = 0
        self._db_down = False

    def _event(self, kind, cyc, now, **kw):
        e = {"kind": kind, "cause": cyc["cause"], "cycle_id": cyc["cycle_id"],
             "severity": cyc["severity_max"], "channels": CHANNELS[cyc["severity_max"]],
             "at": now, "suppressed": cyc["suppressed"]}
        e.update(kw)
        return e

    def ingest(self, cause, severity, cls, now):
        """Return list of events to emit (possibly empty when suppressed).
        Invalid severity never raises: returns an invalid event, no cycle."""
        if severity not in SEVERITY_RANK:
            return [{"kind": "invalid", "reason": "INVALID_SEVERITY",
                     "cause": cause, "severity": severity, "cls": cls, "at": now}]
        with self._lock:
            cyc = self._cycles.get(cause)
            if cyc is None or cyc["state"] == "recovered":
                self._seq += 1
                cyc = {"cause": cause, "cycle_id": self._seq, "state": "open",
                       "first_seen": now, "window_start": now,
                       "severity_max": severity, "suppressed": 0,
                       "escalated": False, "recovered_reported": False,
                       "reported_classes": {cls},
                       "reported_immediate": {cls} if cls in IMMEDIATE_CLASSES else set()}
                self._cycles[cause] = cyc
                return [self._event("immediate" if cls in IMMEDIATE_CLASSES else "alert", cyc, now, cls=cls)]
            # B3: an immediate class first seen mid-cycle is never swallowed
            # by an earlier non-immediate report of the same cause.
            if cls in IMMEDIATE_CLASSES and cls not in cyc.setdefault("reported_immediate", set()):
                cyc["reported_immediate"].add(cls)
                cyc.setdefault("reported_classes", set()).add(cls)
                if SEVERITY_RANK[severity] > SEVERITY_RANK[cyc["severity_max"]]:
                    cyc["severity_max"] = severity
                return [self._event("immediate", cyc, now, cls=cls)]
            # open cycle: severity jump inside window is never swallowed
            if SEVERITY_RANK[severity] > SEVERITY_RANK[cyc["severity_max"]]:
                cyc["severity_max"] = severity
                return [self._event("severity_up", cyc, now)]
            if now - cyc["window_start"] >= WINDOW:
                cyc["window_start"] = now
                return [self._event("alert", cyc, now)]  # cross-window re-report, escalate clock kept
            cyc["suppressed"] += 1
            return []

    def tick(self, now):
        """Escalate cycles open >=2h, exactly once; recovered cycles never escalate."""
        out = []
        with self._lock:
            for cyc in self._cycles.values():
                if cyc["state"] == "open" and not cyc["escalated"] and now - cyc["first_seen"] >= ESCALATE_AFTER:
                    cyc["escalated"] = True
                    out.append(self._event("escalated", cyc, now))
        return out

    def recover(self, cause, now):
        with self._lock:
            cyc = self._cycles.get(cause)
            if cyc is None or cyc["state"] == "recovered" or cyc["recovered_reported"]:
                return []
            cyc["state"] = "recovered"
            cyc["recovered_reported"] = True
            return [self._event("recovered", cyc, now)]

    def record_db(self, ok, now):
        """Debounce DB disconnect: alert only after N consecutive fails, recover after M oks."""
        with self._lock:
            if ok:
                self._db_fail = 0
                self._db_ok += 1
                if self._db_down and self._db_ok >= self.db_ok_threshold:
                    self._db_down = False
                    self._db_ok = 0
                    return self._db_recover(now)
                return []
            self._db_ok = 0
            self._db_fail += 1
            if not self._db_down and self._db_fail >= self.db_fail_threshold:
                self._db_down = True
                self._db_fail = 0
                return self._db_alert(now)
            return []

    def _db_alert(self, now):
        # reuse ingest logic without re-taking lock: inline cycle creation
        cause = "db_disconnect"
        cyc = self._cycles.get(cause)
        if cyc is None or cyc["state"] == "recovered":
            self._seq += 1
            cyc = {"cause": cause, "cycle_id": self._seq, "state": "open",
                   "first_seen": now, "window_start": now, "severity_max": "critical",
                   "suppressed": 0, "escalated": False, "recovered_reported": False,
                   "reported_classes": {"db"}, "reported_immediate": set()}
            self._cycles[cause] = cyc
            return [self._event("alert", cyc, now)]
        return []

    def _db_recover(self, now):
        cyc = self._cycles.get("db_disconnect")
        if cyc is None or cyc["state"] == "recovered":
            return []
        cyc["state"] = "recovered"
        cyc["recovered_reported"] = True
        return [self._event("recovered", cyc, now)]
