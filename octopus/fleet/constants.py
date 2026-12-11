from datetime import timedelta

LEASE_DEFAULT = timedelta(minutes=60)      # renewed to now+lease on every heartbeat
LEASE_MAX = timedelta(hours=4)             # longest lease a claimer may declare
HEARTBEAT_MAX_GAP = timedelta(minutes=30)  # lease holders must beat at least this often
BREAKER_SAME_METHOD = 2                    # same method tag fails 2x -> banned, switch route
BREAKER_TASK_ATTEMPTS = 3                  # 3 failed attempts -> task blocked, escalate to lead
SNAPSHOT_MAX_LINES = 20
QUESTION_DEFAULT_AFTER = timedelta(hours=24)  # reversible questions only
LEAD_ROLE = "lead"
USER_ROLE = "user"

__all__ = [n for n in dir() if n.isupper()]
