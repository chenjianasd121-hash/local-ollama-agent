import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch
from uuid import uuid4

from automation import AutomationService
from automation_store import AutomationStore, next_slot, plan_fields
from chat_ollama import capture_chat_usage, send_chat
from personal_store import PersonalError
from web_chat import ChatServer


BASE = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc).timestamp()


def spec(**changes):
    return plan_fields(dict(name="验收定时计算", tool="calculate", content="12.5 - 0.4", frequency="once",
                           date="2026-12-23", time="09:01", zone="UTC", missed="skip", retries=0, weekday=3)
                       | changes)


class AutomationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.now = BASE
        self.profile = str(uuid4())
        self.store = self.new_store()

    def new_store(self):
        return AutomationStore(self.path, clock=lambda: self.now)

    def test_real_calculator_slot_claim_once_across_workers_and_restart(self):
        plan = self.store.save_job(self.profile, spec())
        self.assertIsNone(self.store.claim("early"))
        self.now += 60
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda owner: self.new_store().claim(owner), ("worker-a", "worker-b")))
        (run,) = [row for row in results if row]
        detail = AutomationService.invoke("calculate", json.loads(run["spec"]), run)
        self.assertEqual(detail["结果"], "12.1")
        owner = "worker-a" if results[0] else "worker-b"
        self.assertTrue(self.store.begin_tool(run["id"], owner, "计算器"))
        self.store.finish(run["id"], owner, "done", result=detail)
        restarted = self.new_store()
        self.assertIsNone(restarted.claim("after-restart"))
        self.assertEqual(restarted.runs(self.profile,"all",plan["id"])["summary"]["total"], 1)
        saved = restarted.run(self.profile,run["id"])
        self.assertEqual(saved["trigger"],"schedule")
        self.assertEqual(saved["scheduled_at"],self.now)
        self.assertEqual(saved["status"],"done")
        self.assertEqual(saved["model_calls"],0)
        self.assertEqual([item["name"] for item in saved["events"]],
                         ["调度已触发","开始执行","权限校验","计算器","运行完成"])
        with self.assertRaises(PersonalError):
            restarted.run(str(uuid4()),run["id"])

    def test_periodic_zone_and_recovery_policy(self):
        utc = spec(frequency="weekly", zone="UTC", time="09:07", weekday=3)
        sh = spec(frequency="weekly", zone="Asia/Shanghai", time="17:07", weekday=3)
        self.assertEqual(next_slot(utc,BASE),next_slot(sh,BASE))
        recurring = self.store.save_job(self.profile, spec(frequency="daily", missed="once"))
        skipped = self.store.save_job(self.profile, spec(name="跳过", missed="skip"))
        self.now += 60 + 3 * 86400 + 120
        recovery = self.store.claim("worker")
        self.assertEqual(recovery["trigger"],"recovery")
        self.assertEqual(recovery["scheduled_at"],BASE + 60 + 3 * 86400)
        (skipped_run,) = self.store.runs(self.profile,"all",skipped["id"])["runs"]
        self.assertEqual(skipped_run["status"],"skipped")
        self.assertIsNone(skipped_run["started_at"])
        self.store.finish(recovery["id"],"worker","done",result={"结果":"12.1"})
        self.assertIsNone(self.store.claim("worker"))
        self.assertEqual(self.store.runs(self.profile,"all",recurring["id"])["summary"]["total"],1)

    def test_pause_resume_cancel_and_revision(self):
        plan = self.store.save_job(self.profile,spec())
        paused = self.store.set_job_state(self.profile,plan["id"],"pause",plan["revision"])
        self.assertIsNone(paused["next_at"])
        with self.assertRaises(PersonalError):
            self.store.set_job_state(self.profile,plan["id"],"resume",plan["revision"])
        resumed = self.store.set_job_state(self.profile,plan["id"],"resume",paused["revision"])
        stopped = self.store.set_job_state(self.profile,plan["id"],"cancel",resumed["revision"])
        self.assertEqual(stopped["status"],"cancelled")
        self.now += 60
        self.assertIsNone(self.store.claim("worker"))
        self.assertEqual(self.store.runs(self.profile,"all")["runs"],[])

    def test_cancel_running_and_duplicate_requests(self):
        plan = self.store.save_job(self.profile,spec())
        key = str(uuid4())
        created = self.store.manual(self.profile,plan["id"],key)
        self.assertEqual(self.store.manual(self.profile,plan["id"],key)["id"],created["id"])
        with self.assertRaises(PersonalError):
            self.store.manual(self.profile,plan["id"],str(uuid4()))
        run = self.store.claim("worker")
        self.assertTrue(self.store.cancel_run(self.profile,run["id"])["stop_requested"])
        self.assertFalse(self.store.begin_tool(run["id"],"worker","计算器"))
        self.store.finish(run["id"],"worker","cancelled")
        self.assertEqual(self.store.run(self.profile,run["id"])["status"],"cancelled")
        self.assertEqual(self.store.jobs(self.profile)[0]["next_at"],plan["next_at"])

    def test_expired_lease_fails_and_retry_has_a_separate_receipt(self):
        plan = self.store.save_job(self.profile,spec(retries=1))
        self.now += 60
        original = self.store.claim("stopped")
        self.now += 91
        retry = self.new_store().claim("replacement")
        self.store.finish(original["id"],"stopped","done",result={"状态":"旧执行者不能写入"})
        self.assertEqual(retry["parent_id"],original["id"])
        self.assertEqual(retry["attempt"],2)
        self.assertEqual(retry["trigger"],"retry")
        self.assertEqual(self.store.run(self.profile,original["id"])["status"],"failed")
        self.store.finish(retry["id"],"replacement","failed",reason="预期失败")
        self.assertIsNone(self.store.claim("replacement"))
        self.assertEqual(self.store.runs(self.profile,"all",plan["id"])["summary"]["total"],2)

    def test_logging_uses_provider_counts_and_marks_partial_counts_unknown(self):
        full = {"message":{"role":"assistant","content":"返回"},"prompt_eval_count":12,"eval_count":8}
        with patch("chat_ollama.request_ollama",side_effect=[full,{"message":full["message"]}]), capture_chat_usage() as usage:
            send_chat([])
            self.assertEqual(usage.tokens,20)
            send_chat([])
            self.assertEqual(usage.calls,2)
            self.assertIsNone(usage.tokens)

    def test_chat_approval_log_is_scoped_and_settles_once(self):
        approval_id = str(uuid4())
        self.store.agent_log(self.profile, started=self.now-2, calls=2, tokens=55, approval_id=approval_id,
                             steps=[{"at":self.now,"name":"创建任务","status":"waiting",
                                     "duration_ms":5,"detail":"等待用户审批写入。"}])
        (row,) = self.store.runs(self.profile,"all")["runs"]
        self.assertEqual(row["status"],"waiting")
        self.assertEqual(row["tokens"],55)
        result = {approval_id:{"status":"approved","task_id":str(uuid4()),
                               "expires":self.now+1800,"decided":self.now}}
        self.store.reconcile_approvals(str(uuid4()),result)
        self.assertEqual(self.store.run(self.profile,row["id"])["status"],"waiting")
        self.store.reconcile_approvals(self.profile,result)
        self.store.reconcile_approvals(self.profile,result)
        run = self.store.run(self.profile,row["id"])
        self.assertEqual(run["status"],"done")
        self.assertEqual([stamp["name"] for stamp in run["events"]],["创建任务","权限审批结果"])

    def test_real_api_profile_guard_and_disabled_tool(self):
        with ChatServer(0,"test:latest",self.path) as server:
            thread = Thread(target=server.serve_forever,kwargs={"poll_interval":0.01},daemon=True)
            thread.start()
            address = f"http://127.0.0.1:{server.server_port}"

            def http(path, data=None, *, method=None, origin=address, actor=self.profile):
                body = None if data is None else json.dumps(data).encode()
                headers = {"Content-Type":"application/json","X-Local-Profile":actor,"Origin":origin}
                with urlopen(Request(address + path,data=body,headers=headers,method=method),timeout=4) as response:
                    return json.load(response)

            try:
                server.tools.configure(self.profile,"calculate",0,enabled=False)
                now = datetime.now(timezone.utc).timestamp()
                future = datetime.fromtimestamp(now + 300,timezone.utc)
                plan = http("/api/automation/plans",spec(date=future.date().isoformat(),time=future.strftime("%H:%M")))["plan"]
                with self.assertRaises(HTTPError) as foreign:
                    http(f"/api/automation/plans/{plan['id']}/run",{"request_id":str(uuid4())},actor=str(uuid4()))
                self.assertEqual(foreign.exception.code,404)
                foreign.exception.close()
                with self.assertRaises(HTTPError) as external:
                    http("/api/automation/plans",origin="https://example.invalid")
                self.assertEqual(external.exception.code,403)
                external.exception.close()
                with self.assertRaises(HTTPError) as write_tool:
                    http("/api/automation/plans",dict(spec(),tool="create_task"))
                self.assertEqual(write_tool.exception.code,400)
                write_tool.exception.close()
                run = http(f"/api/automation/plans/{plan['id']}/run",{"request_id":str(uuid4())})["run"]
                deadline = monotonic() + 4
                while monotonic() < deadline:
                    actual = http(f"/api/automation/runs/{run['id']}")["run"]
                    if actual["status"] == "failed":
                        break
                    sleep(0.04)
                self.assertEqual(actual["status"],"failed")
                self.assertIsNone(actual["result"])
                self.assertNotIn("计算器",[event["name"] for event in actual["events"]])
                with closing(sqlite3.connect(server.automation.store.path)) as db:
                    self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0],"ok")
            finally:
                server.shutdown()
                thread.join(timeout=3)
