"""Per-visitor limits, admin lockout and upload checks. Gemini is faked: no quota is used.

    .venv\\Scripts\\python tests\\test_limits.py
"""
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from app import config, limits, llm, rag
from app.limits import Limit, Limiter
from app.main import app

client = TestClient(app, raise_server_exceptions=False)
calls = {"gemini": 0}


def fake_answer(message, history):
    calls["gemini"] += 1
    return [], iter(["ok"])


def ask(ip="1.1.1.1", forwarded=None):
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    with patch.object(rag, "answer", fake_answer), patch.object(limits, "visitor_ip", lambda r: forwarded or ip):
        return client.post("/api/chat", json={"message": "hello"}, headers=headers)


results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


# ---- the sliding window itself ----
lim = Limiter(Limit(3, 60), Limit(5, 3600))
for t in (0, 1, 2):
    lim.record("a", now=t)
check("3rd question in a minute is the last allowed", lim.retry_after("a", now=3) == 57, lim.retry_after("a", now=3))
check("allowed again after the minute passes", lim.retry_after("a", now=61) == 0)
for t in (61, 62):
    lim.record("a", now=t)
check("hourly limit applies after 5 questions", lim.retry_after("a", now=200) == 3400, lim.retry_after("a", now=200))
check("other visitors are not affected", lim.retry_after("b", now=200) == 0)
check("a limit of 0 means off", Limiter(Limit(0, 60)).retry_after("x") == 0)

# ---- through the API ----
limits.questions.reset()
codes = [ask().status_code for _ in range(config.QUESTIONS_PER_10_MIN)]
blocked = ask()
check(f"first {config.QUESTIONS_PER_10_MIN} questions answered", codes == [200] * config.QUESTIONS_PER_10_MIN, codes)
check("next question gets 429", blocked.status_code == 429, blocked.status_code)
check("429 says when to come back", "try again in" in blocked.json()["detail"] and bool(blocked.headers.get("retry-after")))
check("blocked question never reaches Gemini", calls["gemini"] == config.QUESTIONS_PER_10_MIN, calls)
check("a different visitor can still ask", ask(ip="2.2.2.2").status_code == 200)
before = calls["gemini"]
bad = client.post("/api/chat", json={"message": "   "})
check("invalid message is rejected without counting or calling Gemini", bad.status_code == 422 and calls["gemini"] == before)

day = Limiter(Limit(10, 600), Limit(40, 86_400))
for i in range(40):
    day.record("d", now=i * 61)  # spread out so only the daily limit bites
wait = day.retry_after("d", now=40 * 61)
check("daily limit of 40 applies", wait > 3600, wait)

# ---- proxy header ----
from starlette.requests import Request

def req(headers):
    return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()], "client": ("10.0.0.1", 1)})

with patch.object(config, "TRUST_PROXY", False):
    check("X-Forwarded-For ignored by default (can't be spoofed)", limits.visitor_ip(req({"X-Forwarded-For": "9.9.9.9"})) == "10.0.0.1")
with patch.object(config, "TRUST_PROXY", True):
    check("X-Forwarded-For used when TRUST_PROXY=1", limits.visitor_ip(req({"X-Forwarded-For": "9.9.9.9"})) == "9.9.9.9")
    check("faked X-Forwarded-For entry ignored (proxy's entry wins)", limits.visitor_ip(req({"X-Forwarded-For": "6.6.6.6, 9.9.9.9"})) == "9.9.9.9")
with patch.object(config, "TRUST_PROXY", 2):
    check("TRUST_PROXY=2 takes the second entry from the right", limits.visitor_ip(req({"X-Forwarded-For": "6.6.6.6, 9.9.9.9, 172.16.0.1"})) == "9.9.9.9")

# ---- admin lockout ----
limits.admin_failures.reset()
wrong = [client.get("/api/admin/check", headers={"X-Admin-Password": f"guess{i}"}).status_code for i in range(6)]
check("5 wrong passwords then locked out", wrong == [401] * 5 + [429], wrong)
right = client.get("/api/admin/check", headers={"X-Admin-Password": config.ADMIN_PASSWORD})
check("even the right password waits during lockout", right.status_code == 429, right.status_code)
limits.admin_failures.reset()
check("right password works after lockout ends", client.get("/api/admin/check", headers={"X-Admin-Password": config.ADMIN_PASSWORD}).status_code == 200)

# ---- upload checks (nothing should be written or indexed) ----
auth = {"X-Admin-Password": config.ADMIN_PASSWORD}
with patch("app.ingest.ingest_all", lambda: {"indexed": "fake"}):
    big = client.post("/api/upload", headers=auth, files={"files": ("big.txt", io.BytesIO(b"x" * (config.MAX_UPLOAD_MB * 1024 * 1024 + 1)))})
    mixed = client.post("/api/upload", headers=auth, files=[("files", ("good.txt", b"hello")), ("files", ("bad.exe", b"MZ"))])
check("file over the size limit rejected", big.status_code == 413, big.status_code)
check("bad file in a batch saves nothing", mixed.status_code == 400 and not (config.DATA_DIR / "good.txt").exists())
check("nothing left in data folder", not (config.DATA_DIR / "big.txt").exists())

print(f"\n{sum(results)}/{len(results)} passed, Gemini calls made: 0 real ({calls['gemini']} faked)")
sys.exit(0 if all(results) else 1)
