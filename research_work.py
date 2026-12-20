"""Local non-order research only. Durable per-attempt ceilings, results and projection outbox."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import re
import threading
import uuid


_KST = timezone(timedelta(hours=9))
_ERRORS = {
    "auth": "인증 실패 · 연결 중지",
    "quota": "한도 확인 필요",
    "transient": "일시 장애 · 재시도 소진",
    "timeout": "응답 유실 · 비용 대조 필요",
    "invalid": "응답 검증 실패",
}
_SCHEMA = (
    """CREATE TABLE attempts (
        id TEXT PRIMARY KEY, day TEXT, kind TEXT, mode TEXT, model TEXT, retry INTEGER,
        maximum INTEGER, spent INTEGER, input INTEGER, output INTEGER, delay_ms INTEGER,
        job TEXT, symbol TEXT, status TEXT)""",
    """CREATE TABLE jobs (
        id TEXT PRIMARY KEY, source INTEGER, version INTEGER, started REAL, deadline REAL,
        model TEXT, handoff INTEGER, handoffs INTEGER, status TEXT, reason TEXT, remember INTEGER)""",
    """CREATE TABLE targets (
        job TEXT, symbol TEXT, position INTEGER, attempt TEXT, result TEXT, projected INTEGER,
        PRIMARY KEY(job,symbol))""",
    "CREATE TABLE disabled (model TEXT PRIMARY KEY)",
)


class OutOfBudget(ValueError):
    pass


def _valid_result(result, model, symbol, started):
    fields = {"symbol", "model", "evidence", "as_of", "dataset", "analyzed_at", "score",
              "calibration", "horizon"}
    if (type(result) is not dict or result.keys() != fields or result["model"] != model
            or result["symbol"] != symbol or result["dataset"] != "synthetic-15.v1"
            or result["as_of"] != started or result["evidence"] != "fixture-"+symbol
            or type(result["score"]) not in (int, float) or not -1 <= result["score"] <= 1
            or result["calibration"] != "raw-direction-5m.v1" or result["horizon"] != 300):
        return False
    try:
        at = datetime.fromisoformat(result["analyzed_at"])
        return (at.tzinfo == _KST and at.isoformat() == result["analyzed_at"]
                and 0 <= (at-datetime.fromtimestamp(started, _KST)).total_seconds() < 300)
    except (TypeError, ValueError, OverflowError):
        return False


class Work:
    """A controller connection is independent of the chat and trading connections."""

    def __init__(self, conn, clock, *, create):
        self.conn = conn
        self.clock = clock
        self.lock = threading.RLock()
        if create:
            for sql in _SCHEMA:
                conn.execute(sql)

    @contextmanager
    def write(self):
        with self.lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            yield self.conn

    def _day(self):
        return datetime.fromtimestamp(self.clock(), _KST).date().isoformat()

    def recover(self):
        """Never reissue a call on startup or infer zero cost from a lost response."""
        with self.write() as db:
            db.execute("UPDATE attempts SET status='unknown' WHERE spent IS NULL AND status='sent'")
            db.execute("UPDATE jobs SET status='paused',reason='재시작 · 미완료 항목 확인 필요' "
                       "WHERE status='running'")

    def _reserve(self, kind, model, maximum, policy, retry, job=None, symbol=None):
        db = self.conn
        if (kind not in ("chat", "summary", "research") or model not in ("A", "B")
                or type(maximum) is not int or maximum <= 0 or type(policy) is not dict
                or policy.get("mode") not in ("auto", "off", "turn")
                or any(type(policy.get(k)) is not int for k in ("daily", "monthly"))):
            raise ValueError("호출 범위와 예산을 확인하세요.")
        if db.execute("SELECT 1 FROM disabled WHERE model=?", (model,)).fetchone():
            raise OutOfBudget(_ERRORS["auth"])
        cost = self.cost()
        if (maximum + cost["reserved"] + cost["spent"] > policy["daily"]
                or maximum + cost["reserved"] + cost["month"] > policy["monthly"]):
            raise OutOfBudget("모의 비용 예약 한도 초과 · 일별·월별 예산과 미확정액을 확인하세요.")
        attempt = uuid.uuid4().hex
        db.execute("INSERT INTO attempts VALUES(?,?,?,?,?,?,?,NULL,0,0,0,?,?,'sent')",
                   (attempt, self._day(), kind, policy["mode"], model, int(retry), maximum, job, symbol))
        return attempt

    def reserve(self, kind, model, maximum, policy):
        if kind not in ("chat", "summary"):
            raise ValueError("연구 작업은 고정된 대상만 호출할 수 있습니다.")
        with self.write():
            return self._reserve(kind, model, maximum, policy, False)

    def cost(self, mode=None):
        """Token counts and delay are daily. Summary and retry are subsets of daily units."""
        day = self._day()
        with self.lock:
            row = self.conn.execute("""
                SELECT sum(CASE WHEN day=? THEN spent END),
                       sum(CASE WHEN day LIKE ? THEN spent END),
                       sum(CASE WHEN spent IS NULL THEN maximum END),
                       sum(CASE WHEN day=? THEN input END),
                       sum(CASE WHEN day=? THEN output END),
                       sum(CASE WHEN day=? AND kind='summary' THEN spent END),
                       sum(CASE WHEN day=? AND retry=1 THEN spent END),
                       sum(CASE WHEN day=? THEN delay_ms END)
                FROM attempts WHERE (? IS NULL OR mode=?)""",
                (day, day[:7]+"%", day, day, day, day, day, mode, mode)).fetchone()
        names = ("spent", "month", "reserved", "input", "output", "summary", "retry", "delay_ms")
        return dict(zip(names, (value or 0 for value in row)))

    def _settle(self, attempt, cost, inputs, outputs, delay, code):
        db = self.conn
        row = db.execute("SELECT maximum,spent,job,symbol,model FROM attempts WHERE id=?",
                         (attempt,)).fetchone()
        if (not row or any(type(v) is not int or v < 0 for v in (inputs, outputs, delay))
                or (code != "ok" and code not in _ERRORS)
                or (code != "timeout" and (type(cost) is not int or not 0 <= cost <= row[0]))):
            raise ValueError("호출 비용과 응답 상태를 확인하세요.")
        if row[1] is not None:
            return None
        if code == "auth":
            db.execute("INSERT OR IGNORE INTO disabled VALUES(?)", (row[4],))
        db.execute("UPDATE attempts SET spent=?,input=?,output=?,delay_ms=?,status=? WHERE id=?",
                   (None if code == "timeout" else cost, inputs, outputs, delay, code, attempt))
        return row[2:]

    def settle(self, attempt, cost, inputs, outputs, delay, code="ok"):
        with self.write():
            self._settle(attempt, cost, inputs, outputs, delay, code)

    def job(self):
        with self.lock:
            cur = self.conn.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                return None
            job = dict(zip((c[0] for c in cur.description), row))
            targets = self.conn.execute("SELECT symbol,result FROM targets WHERE job=? ORDER BY position",
                                        (job["id"],)).fetchall()
            results = [json.loads(result) for _, result in targets if result]
            return dict(job, total=len(targets), completed=len(results), results=results,
                        remaining=[s for s, result in targets if not result])

    def start(self, source, version, symbols, policy, *, purpose="research"):
        fixed = tuple(symbols)
        if (purpose != "research" or not 1 <= len(fixed) <= 100
                or any(type(x) is not int or x <= 0 for x in (source, version))
                or any(type(s) is not str or not re.fullmatch("[0-9]{6}", s) for s in fixed)
                or len(set(fixed)) != len(fixed) or type(policy.get("handoff")) is not bool
                or type(policy.get("save")) is not bool):
            raise ValueError("주문 권한 없는 연구 범위와 고정 종목을 확인하세요.")
        with self.write() as db:
            existing = self.job()
            if existing and existing["status"] in ("running", "paused"):
                raise ValueError("이전 연구를 재개하거나 중지하세요.")
            now = self.clock()
            job = uuid.uuid4().hex
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,'A',?,0,'running','',?)",
                       (job, source, version, now, now+300, policy["handoff"], policy["save"]))
            db.executemany("INSERT INTO targets VALUES(?,?,?,NULL,NULL,0)",
                           ((job, symbol, i) for i, symbol in enumerate(fixed)))
            return job

    def resume(self, version, policy):
        """A fresh user command approves the current version for unfinished work only."""
        with self.write() as db:
            job = self.job()
            if not job or job["status"] != "paused" or self.clock() >= job["deadline"]:
                raise ValueError("재개할 수 있는 기한 내 작업이 없습니다.")
            db.execute("UPDATE jobs SET status='running',reason='',version=?,handoff=?,"
                       "remember=remember AND ? WHERE id=?",
                       (version, policy["handoff"], policy["save"], job["id"]))
            db.execute("UPDATE targets SET attempt=NULL WHERE job=? AND result IS NULL", (job["id"],))
            return job["id"]

    def stop(self, *, paused=False, source=None):
        with self.write() as db:
            if paused:
                db.execute("UPDATE jobs SET status='paused',reason='설정 변경 · 재개 확인 필요' "
                           "WHERE status='running'")
            else:
                db.execute("UPDATE jobs SET status='stopped',reason='중지됨' "
                           "WHERE status IN ('paused','running') AND (? IS NULL OR source=?)", (source, source))

    def _pause(self, job, reason):
        self.conn.execute("UPDATE jobs SET status='paused',reason=? WHERE id=?", (reason, job["id"]))

    def request(self, job_id, version, policy, maximum):
        """A's synthetic quota is ten results per run. B accepts public fixture ids only."""
        with self.write() as db:
            job = self.job()
            if not job or job["id"] != job_id or job["status"] != "running":
                return None
            if job["version"] != version or self.clock() >= job["deadline"]:
                self._pause(job, "기한 만료 또는 설정 변경")
                return None
            if job["model"] == "A" and job["completed"] >= 10:
                if not job["handoff"] or policy.get("handoff") is not True:
                    self._pause(job, "모형 A 한도 소진 · 모형 B 인계 허용 후 재개하세요.")
                    return None
                db.execute("UPDATE jobs SET model='B',handoffs=1 WHERE id=?", (job_id,))
                job["model"] = "B"
            if job["model"] == "B" and (not job["handoff"] or policy.get("handoff") is not True):
                self._pause(job, "인계 권한 없음")
                return None
            symbol = job["remaining"][0]
            prior = db.execute("SELECT a.status,a.id=t.attempt FROM attempts a JOIN targets t "
                               "ON a.job=t.job AND a.symbol=t.symbol WHERE a.job=? AND a.symbol=? "
                               "ORDER BY a.rowid DESC LIMIT 1", (job_id, symbol)).fetchone()
            if prior and prior[0] == "sent" and prior[1]:
                return None
            try:
                attempt = self._reserve("research", job["model"], maximum, policy, bool(prior), job_id, symbol)
            except OutOfBudget as exc:
                self._pause(job, str(exc))
                return None
            db.execute("UPDATE targets SET attempt=? WHERE job=? AND symbol=?", (attempt, job_id, symbol))
            return dict(attempt=attempt, model=job["model"], symbol=symbol, as_of=job["started"],
                        version=version, dataset="synthetic-15.v1")

    def finish(self, request, version, result, cost, inputs, outputs, delay, code="ok"):
        """Settle stale calls too. Atomically publish exactly one result and its outbox flag."""
        attempt = request["attempt"]
        with self.write() as db:
            record = self._settle(attempt, cost, inputs, outputs, delay, code)
            if not record:
                return False
            job_id, symbol, model = record
            job = self.job()
            if (not job or job["id"] != job_id or job["status"] != "running"
                    or job["version"] != version or version != request["version"]
                    or model != request["model"] or symbol != request["symbol"]
                    or not db.execute("SELECT 1 FROM targets WHERE job=? AND symbol=? AND attempt=? "
                                      "AND result IS NULL", (job_id, symbol, attempt)).fetchone()):
                return False
            if self.clock() >= job["deadline"]:
                self._pause(job, "기한 만료")
                return False
            if code != "ok":
                retries = db.execute("SELECT count(*) FROM attempts WHERE job=? AND symbol=?",
                                     (job_id, symbol)).fetchone()[0]
                if code != "transient" or retries >= 2:
                    self._pause(job, _ERRORS[code])
                return False
            if not _valid_result(result, model, symbol, job["started"]):
                self._pause(job, _ERRORS["invalid"])
                return False
            db.execute("UPDATE targets SET result=?,projected=? WHERE job=? AND symbol=?",
                       (json.dumps(result), int(not job["remember"]), job_id, symbol))
            if job["completed"]+1 == job["total"]:
                db.execute("UPDATE jobs SET status='completed',reason='' WHERE id=?", (job_id,))
            return True

    def pending(self):
        with self.lock:
            return self.conn.execute("SELECT job,symbol,source,result,version FROM targets JOIN jobs "
                                     "ON jobs.id=targets.job WHERE result IS NOT NULL AND projected=0").fetchall()

    def acknowledge(self, job, symbol):
        with self.write() as db:
            db.execute("UPDATE targets SET projected=1 WHERE job=? AND symbol=?", (job, symbol))
