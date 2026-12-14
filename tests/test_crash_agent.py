"""오프라인 단위 테스트 (API 호출 없음).

실행:
  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from crash_agent import agent, db, llm, log_parser, prompts, tools
from crash_agent.config import SAMPLES_DIR, AppConfig, Limits
from eval import run_eval


class _FakeProvider(llm.Provider):
    name = "fake"
    supports_web_search = False

    def __init__(self, turns: list[llm.Turn]):
        self._turns = list(turns)
        self.seen_systems: list[str] = []

    def start(self, text: str) -> list[dict]:
        return [{"role": "user", "text": text}]

    def step(self, model, system, history, specs, effort):
        self.seen_systems.append(system)
        return self._turns.pop(0)

    def append_assistant(self, history, turn):
        history.append({"role": "assistant", "calls": [
            {"id": c.id, "name": c.name, "args": c.args} for c in turn.tool_calls
        ]})

    def pending_tool_calls(self, history):
        if not history or history[-1].get("role") != "assistant":
            return None
        return [llm.ToolCall(c["id"], c["name"], c["args"]) for c in history[-1]["calls"]]

    def append_tool_results(self, history, results):
        history.append({"role": "user", "results": [
            {"id": c.id, "name": c.name, "out": out, "is_err": is_err} for c, out, is_err in results
        ]})

    def append_user_text(self, history, text):
        history.append({"role": "user", "text": text})

    def structured(self, model, system, text, schema):
        return {"verdict": "pass", "notes": "ok"}, llm.Usage(model, 10, 5, 0.0)


class LogParserTests(unittest.TestCase):
    def test_all_sample_logs_parse_with_game_frame(self):
        logs = sorted(SAMPLES_DIR.glob("*.log"))
        self.assertEqual(len(logs), 10)
        for p in logs:
            parsed = log_parser.parse_crash_log(p.read_text(encoding="utf-8"))
            self.assertGreater(len(parsed["frames"]), 0, p.name)
            self.assertIsNotNone(parsed["first_game_frame"], p.name)

    def test_mask_user_paths_windows_and_posix(self):
        raw = (
            r"File: C:\Users\alice\Proj\Source\Foo.cpp "
            r"D:/Users/홍길동/Game/Bar.cpp "
            r"/Users/bob/Dev/Baz.cpp /home/carol/src/Qux.cpp"
        )
        masked = log_parser.mask_user_paths(raw)
        self.assertNotIn("alice", masked)
        self.assertNotIn("홍길동", masked)
        self.assertNotIn("bob", masked)
        self.assertNotIn("carol", masked)
        self.assertIn(r"C:\Users\<user>\Proj\Source\Foo.cpp", masked)
        self.assertIn("D:/Users/<user>/Game/Bar.cpp", masked)
        self.assertIn("/Users/<user>/Dev/Baz.cpp", masked)
        self.assertIn("/home/<user>/src/Qux.cpp", masked)

    def test_ensure_and_low_level_fatal_error(self):
        ensure_log = (
            "LogOutputDevice: Error: Ensure condition failed: Target != nullptr "
            "[File:C:\\Users\\dev\\Proj\\Source\\CrashDemo\\Private\\DamageZone.cpp] [Line: 23]\n"
            "[Callstack] UnrealEditor-CrashDemo.dll!ADamageZone::Apply() "
            "[C:\\Users\\dev\\Proj\\Source\\CrashDemo\\Private\\DamageZone.cpp:23]\n"
        )
        parsed = log_parser.parse_crash_log(ensure_log)
        self.assertEqual(parsed["exception"], "ASSERTION")
        self.assertEqual(parsed["assertion"]["line"], 23)
        self.assertEqual(parsed["assertion"]["file"], "Source/CrashDemo/Private/DamageZone.cpp")
        self.assertNotIn("dev", parsed["message"])
        self.assertEqual(parsed["first_game_frame"], 0)

        fatal_log = (
            "LowLevelFatalError [File:C:\\Users\\dev\\Engine\\Source\\Runtime\\D3D12RHI\\Private\\D3D12Util.cpp] "
            "[Line: 873] Device hung\n"
            "[Callstack] 0x00007ffb11111111 UnrealEditor-D3D12RHI.dll!VerifyD3D12Result() []\n"
        )
        parsed_fatal = log_parser.parse_crash_log(fatal_log)
        self.assertEqual(parsed_fatal["exception"], "FATAL_ERROR")
        self.assertEqual(parsed_fatal["assertion"]["line"], 873)
        self.assertIn("Device hung", parsed_fatal["assertion"]["expr"])

    def test_crash_context_runtime_xml_and_thread_fallback_and_xxe_block(self):
        xml_sample = """<?xml version="1.0" encoding="UTF-8"?>
<FGenericCrashContext>
  <RuntimeProperties>
    <CrashType>Crash</CrashType>
    <IsAssert>false</IsAssert>
    <IsEnsure>false</IsEnsure>
    <ErrorMessage>Unhandled Exception: EXCEPTION_ACCESS_VIOLATION reading address 0xffffffffffffffff</ErrorMessage>
    <GameName>UE-CrashDemo</GameName>
    <EngineVersion>5.5.1-37670630</EngineVersion>
    <PlatformName>WindowsEditor</PlatformName>
    <BuildConfiguration>Development</BuildConfiguration>
    <CallStack>UnrealEditor_CoreUObject!UObject::ProcessEvent()
UnrealEditor_CrashDemo!UWeaponBase::Fire() [C:\\Users\\alice\\Proj\\Source\\CrashDemo\\Private\\WeaponBase.cpp:16]
UnrealEditor_CrashDemo!ACrashDemoCharacter::Fire() [C:\\Users\\alice\\Proj\\Source\\CrashDemo\\Private\\CrashDemoCharacter.cpp:45]
UnrealEditor_Engine!APlayerController::ProcessPlayerInput()
kernel32</CallStack>
  </RuntimeProperties>
</FGenericCrashContext>"""
        parsed = log_parser.parse_crash_log(xml_sample)
        self.assertEqual(parsed["exception"], "EXCEPTION_ACCESS_VIOLATION")
        self.assertEqual(parsed["address"], "0xffffffffffffffff")
        self.assertEqual(parsed["first_game_frame"], 1)
        self.assertEqual(parsed["frames"][0]["is_engine"], True)
        self.assertEqual(parsed["frames"][1]["file"], "Source/CrashDemo/Private/WeaponBase.cpp")
        self.assertEqual(parsed["frames"][1]["line"], 16)
        self.assertEqual(parsed["frames"][-1]["module"], "kernel32")
        self.assertTrue(parsed["frames"][-1]["is_engine"])
        self.assertEqual(parsed["context"]["game_name"], "UE-CrashDemo")
        self.assertEqual(parsed["context"]["platform"], "WindowsEditor")

        # DB 저장 전 마스킹을 거쳐도 XML이 깨지지 않고 파싱돼야 한다
        masked_xml = log_parser.mask_user_paths(xml_sample)
        self.assertNotIn("alice", masked_xml)
        self.assertEqual(log_parser.parse_crash_log(masked_xml)["first_game_frame"], 1)

        thread_fallback_xml = """<FGenericCrashContext>
  <RuntimeProperties>
    <IsEnsure>true</IsEnsure>
    <ErrorMessage>Ensure condition failed: Weapon != nullptr [File:D:\\Proj\\Source\\CrashDemo\\Private\\WeaponBase.cpp] [Line: 16]</ErrorMessage>
    <CallStack></CallStack>
    <Threads>
      <Thread><IsCrashed>false</IsCrashed><ThreadName>RenderThread</ThreadName><CallStack>UnrealEditor_RenderCore!Tick()</CallStack></Thread>
      <Thread><IsCrashed>true</IsCrashed><ThreadName>GameThread</ThreadName><CallStack>UnrealEditor_CrashDemo!UWeaponBase::Fire() [D:\\Proj\\Source\\CrashDemo\\Private\\WeaponBase.cpp:16]</CallStack></Thread>
    </Threads>
  </RuntimeProperties>
</FGenericCrashContext>"""
        parsed_th = log_parser.parse_crash_log(thread_fallback_xml)
        self.assertEqual(parsed_th["exception"], "ASSERTION")
        self.assertEqual(parsed_th["first_game_frame"], 0)
        self.assertEqual(parsed_th["context"]["thread_name"], "GameThread")

        xxe_xml = """<?xml version="1.0"?>
<!DOCTYPE foo [ <!ENTITY xxe "boom"> ]>
<FGenericCrashContext><RuntimeProperties><CallStack>UnrealEditor_CrashDemo!Foo()</CallStack></RuntimeProperties></FGenericCrashContext>"""
        parsed_xxe = log_parser.parse_crash_log(xxe_xml)
        self.assertEqual(parsed_xxe["frames"], [])


class DbAndAgentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmp.name) / "test.sqlite3"
        self._orig_db = db.DB_PATH
        db.DB_PATH = self._db_path
        db._initialized_dbs.clear()

    def tearDown(self):
        db.DB_PATH = self._orig_db
        db._initialized_dbs.clear()
        self._tmp.cleanup()

    def test_create_run_masks_pii_and_wal_and_latest_report_query(self):
        run_id = db.create_run(
            r"[Callstack] 0x01 UnrealEditor-CrashDemo.dll!Foo() [C:\Users\secret_user\Proj\Source\CrashDemo\Foo.cpp:1]",
            "note", "base", "{}",
        )
        run = db.get_run(run_id)
        self.assertNotIn("secret_user", run["crash_log"])
        self.assertIn(r"C:\Users\<user>\Proj", run["crash_log"])

        with db.connect() as c:
            mode = c.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        db.save_report(run_id, {"category": "NULL_DEREF", "summary": "first"})
        db.save_report(run_id, {"category": "ARRAY_OOB", "summary": "second"})
        run_no_rep = db.create_run("log2", "", "base", "{}")

        rows = {r["id"]: r for r in db.list_runs_with_latest_report(10)}
        self.assertEqual(rows[run_id]["latest_report"]["category"], "ARRAY_OOB")
        self.assertIsNone(rows[run_no_rep]["latest_report"])

    def test_safe_path_and_read_ranges(self):
        run_id = db.create_run("log", "", "base", "{}")
        out, is_err = tools.execute(run_id, "read_source", {
            "reason": "check", "path": "Source/../../app.py", "start_line": 1, "end_line": 10,
        })
        self.assertTrue(is_err)
        self.assertIn("저장소 밖", out["error"])

        out2, is_err2 = tools.execute(run_id, "read_source", {
            "reason": "check",
            "path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp",
            "start_line": 45, "end_line": 54,
        })
        self.assertFalse(is_err2)
        self.assertEqual(db.list_read_ranges(run_id), [("Source/CrashDemo/Private/CrashDemoCharacter.cpp", 45, 54)])
        self.assertEqual(
            agent.evidence_problems(run_id, {"evidence": [{"path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp", "line": 52}]}),
            [],
        )
        self.assertEqual(
            len(agent.evidence_problems(run_id, {"evidence": [{"path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp", "line": 10}]})),
            1,
        )

    def test_repeat_guard_and_deferred_report_save(self):
        run_id = db.create_run("log", "", "base", "{}")
        cfg = AppConfig(limits=Limits(max_same_call_repeats=4))
        provider = _FakeProvider([])
        history: list[dict] = []

        # 1회차: 실제 실행
        c1 = llm.ToolCall("c1", "read_source", {
            "reason": "r1", "path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp",
            "start_line": 1, "end_line": 5,
        })
        agent._handle_tool_calls(run_id, cfg, provider, history, [c1], lambda _m: None)

        # 2~4회차: max_same_call_repeats=4여도 재실행하지 않고 경고 반환
        with mock.patch("crash_agent.tools.execute") as m_exec:
            for cid in ("c2", "c3", "c4"):
                c = llm.ToolCall(cid, "read_source", {
                    "reason": "again", "path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp",
                    "start_line": 1, "end_line": 5,
                })
                agent._handle_tool_calls(run_id, cfg, provider, history, [c], lambda _m: None)
            m_exec.assert_not_called()

        # 5회차(prior=4 >= max_same_call_repeats): 같은 턴에 submit_report가 있어도 고아 리포트를 남기지 않음
        valid_report = {
            "category": "ARRAY_OOB", "summary": "oob", "root_cause": "cause",
            "evidence": [{"path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp", "line": 2, "reason": "r"}],
            "confidence": 0.8, "suggested_fix": "fix", "repro_hint": "hint", "duplicate_of": 0,
        }
        with self.assertRaises(agent.StopRun):
            agent._handle_tool_calls(
                run_id, cfg, provider, history,
                [
                    llm.ToolCall("c5", "submit_report", valid_report),
                    llm.ToolCall("c6", "read_source", {
                        "reason": "too many", "path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp",
                        "start_line": 1, "end_line": 5,
                    }),
                ],
                lambda _m: None,
            )
        self.assertIsNone(db.latest_report(run_id))

    def test_end_to_end_run_and_prompt_without_web_search(self):
        log_text = (SAMPLES_DIR / "01_quickslot_oob.log").read_text(encoding="utf-8")
        cfg = AppConfig()
        run_id = db.create_run(log_text, "note", cfg.label(), agent.config_json(cfg))
        valid_report = {
            "category": "ARRAY_OOB", "summary": "퀵슬롯 인덱스 초과", "root_cause": "1-based index",
            "evidence": [{"path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp", "line": 52, "reason": "호출"}],
            "confidence": 0.9, "suggested_fix": "SlotNumber - 1", "repro_hint": "4번 키", "duplicate_of": 0,
        }
        fake = _FakeProvider([
            llm.Turn("tool_use", "", [llm.ToolCall("t1", "read_source", {
                "reason": "read caller",
                "path": "Source/CrashDemo/Private/CrashDemoCharacter.cpp",
                "start_line": 45, "end_line": 54,
            })], None, "fake-model"),
            llm.Turn("tool_use", "", [llm.ToolCall("t2", "submit_report", valid_report)], None, "fake-model"),
        ])
        with mock.patch("crash_agent.llm.provider_for", return_value=fake):
            status = agent.run(run_id, cfg)

        self.assertEqual(status, "awaiting_approval")
        self.assertNotIn("web_search", fake.seen_systems[0])
        self.assertIn("web_search", prompts.investigator_system(True))
        self.assertIn(prompts.CATEGORY_RULES, prompts.REVIEWER_SYSTEM)
        self.assertIn("소유하는 포인터 선언", prompts.INVESTIGATOR_SYSTEM)


class LlmAndEvalTests(unittest.TestCase):
    def test_gemini_provider_no_shared_retry_state_and_fast_fail_per_day(self):
        self.assertFalse(hasattr(llm.GeminiProvider, "last_retries"))

        from google.genai import errors

        per_day_err = errors.APIError(429, {"error": {"code": 429, "message": "GenerateRequestsPerDayPerProjectPerModel"}})
        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=mock.Mock(side_effect=per_day_err)))
        with mock.patch("crash_agent.llm.gemini_client", return_value=fake_client), \
             mock.patch("crash_agent.llm.time.sleep") as m_sleep:
            with self.assertRaises(llm.LLMError) as ctx:
                llm.GeminiProvider._call(model="gemini-3.5-flash-lite", contents="hi")
            self.assertIn("일일 요청 한도", str(ctx.exception))
            m_sleep.assert_not_called()

    def test_gemini_step_maps_effort_to_thinking_config(self):
        fake_resp = SimpleNamespace(
            usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=2),
            candidates=[SimpleNamespace(
                finish_reason=SimpleNamespace(name="STOP"),
                content=SimpleNamespace(
                    parts=[SimpleNamespace(function_call=None, text="done", thought=False)],
                    model_dump=lambda **kw: {"role": "model", "parts": [{"text": "done"}]},
                ),
            )],
        )
        captured = {}

        def fake_call(**kw):
            captured.update(kw)
            return fake_resp, 1

        provider = llm.GeminiProvider()
        with mock.patch.object(llm.GeminiProvider, "_call", side_effect=fake_call):
            turn = provider.step("gemini-3.5-flash-lite", "sys", provider.start("hi"), tools.tool_specs(), "high")

        self.assertEqual(turn.retries, 1)
        self.assertEqual(turn.tokens_out, 7)
        self.assertIsNotNone(captured["config"].thinking_config)
        self.assertEqual(captured["config"].thinking_config.thinking_level.name, "HIGH")

    def test_eval_summarize_does_not_mark_stopped_without_report_as_format_corruption(self):
        rows = [
            {
                "config": "max8", "scenario": "S01", "run_id": "aaa", "status": "stopped",
                "stop_reason": "도구 호출 8회 (한도 8)", "seconds": 10.0, "cost": 0.0,
                "tool_calls": 8, "tokens_in": 100, "tokens_out": 50,
                "completed": False, "has_report": False, "category_ok": False,
                "location_ok": False, "hallucinated": False, "format_ok": None,
                "category": "-", "verdict": "-",
            },
            {
                "config": "max8", "scenario": "S02", "run_id": "bbb", "status": "awaiting_approval",
                "stop_reason": "", "seconds": 12.0, "cost": 0.0,
                "tool_calls": 4, "tokens_in": 100, "tokens_out": 50,
                "completed": True, "has_report": True, "category_ok": True,
                "location_ok": True, "hallucinated": False, "format_ok": True,
                "category": "GC_DANGLING", "verdict": "pass",
            },
        ]
        md = run_eval.summarize(rows)
        self.assertIn("| max8 | 2 | 50% | 50% | 50% | 0% | 100% |", md)
        fail_line = next(line for line in md.splitlines() if "| aaa |" in line)
        self.assertIn("미완료", fail_line)
        self.assertNotIn("필드 형식 오염", fail_line)
        self.assertNotIn("분류 오답", fail_line)
        self.assertNotIn("위치 누락", fail_line)

    def test_eval_summarize_multi_trial_consistency_and_ranges(self):
        base = {
            "config": "base", "scenario": "S01", "status": "awaiting_approval", "stop_reason": "",
            "cost": 0.0, "tokens_in": 100, "tokens_out": 50,
            "completed": True, "has_report": True, "location_ok": True,
            "hallucinated": False, "format_ok": True, "verdict": "pass",
        }
        rows = [
            {**base, "trial": 1, "run_id": "r1", "seconds": 10.0, "tool_calls": 4, "category_ok": True, "category": "ARRAY_OOB"},
            {**base, "trial": 2, "run_id": "r2", "seconds": 14.0, "tool_calls": 5, "category_ok": False, "category": "ASSERTION"},
            {**base, "trial": 3, "run_id": "r3", "seconds": 12.0, "tool_calls": 4, "category_ok": True, "category": "ARRAY_OOB"},
        ]
        md = run_eval.summarize(rows)
        self.assertIn("× 3회", md)
        self.assertIn("전회 통과율", md)
        self.assertIn("12.0 (10.0~14.0)", md)
        self.assertIn("## 반복 실행 편차 (시나리오별)", md)
        self.assertIn("ARRAY_OOB:2, ASSERTION:1", md)
        self.assertIn("| r2 | base | S01 (#2) |", md)


if __name__ == "__main__":
    unittest.main()
