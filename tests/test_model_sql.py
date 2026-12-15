"""The model_sql tool loop, with the provider call replaced by scripted responses. No network."""
import json
import os
import unittest
from unittest import mock

from whybench.adapters import model_sql


class FakeDB:
    columns = []

    def __init__(self, rows=None):
        self.seen = []
        self.rows = rows or [(42,)]

    def execute(self, sql):
        self.seen.append(sql)
        self.columns = ["n"]
        return self.rows


class FakeTask:
    question = "Is anything unusual?"
    dictionary = "# Dictionary"
    meta = {"window": {"start": "2026-08-03", "end": "2026-08-09"},
            "history": {"start": "2026-02-02"}}

    def __init__(self):
        self.db = FakeDB()
        self.usage, self.info = {}, {}

    def report_usage(self, **counts):
        for k, v in counts.items():
            self.usage[k] = self.usage.get(k, 0) + v

    def report_info(self, **values):
        self.info.update(values)


def call(name, args, call_id):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def reply(*calls, content=None, prompt_tokens=10, cached=0):
    return {"model": "gemini-test-001",
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 5,
                      "total_tokens": prompt_tokens + 5,
                      "prompt_tokens_details": {"cached_tokens": cached}},
            "choices": [{"finish_reason": "tool_calls" if calls else "stop",
                         "message": {"role": "assistant", "content": content,
                                     "tool_calls": list(calls) or None}}]}


SUBMIT = {"verdict": "cause_found", "explanation": "x",
          "causes": [{"filters": [{"column": "region", "value": "north"}],
                      "direction": "up", "kind": "segment_change"}]}


class GeminiLoop(unittest.TestCase):
    def run_script(self, script):
        sent = []

        def fake_post(url, key, body):
            sent.append(json.loads(json.dumps(body)))
            return script.pop(0)

        task = FakeTask()
        env = {"WHYBENCH_MODEL": "gemini-test", "WHYBENCH_EFFORT": "max", "GEMINI_API_KEY": "k"}
        with mock.patch.dict(os.environ, env), mock.patch.object(model_sql, "_post", fake_post):
            answer = model_sql.solve(task)
        return answer, task, sent

    def test_sql_then_submit(self):
        answer, task, sent = self.run_script([
            reply(call("run_sql", {"sql": "SELECT 42"}, "c1")),
            reply(call("submit_answer", SUBMIT, "c2")),
        ])
        self.assertEqual(answer["causes"], [{"filters": {"region": "north"}, "direction": "up",
                                             "kind": "segment_change"}])
        self.assertEqual(task.db.seen, ["SELECT 42"])
        tool_reply = sent[1]["messages"][-1]
        self.assertEqual((tool_reply["role"], tool_reply["tool_call_id"]), ("tool", "c1"))
        self.assertIn("42", tool_reply["content"])
        self.assertEqual(sent[0]["reasoning_effort"], "high")
        self.assertEqual(sent[0]["messages"][0], {"role": "system", "content": model_sql.SYSTEM})
        self.assertEqual(task.usage, {"tokens": 30, "input_tokens": 20, "cached_input_tokens": 0,
                                      "output_tokens": 10})
        self.assertEqual(task.info["model"], "gemini-test-001")
        self.assertEqual(task.info["provider"], "google")

    def test_text_without_a_tool_call_is_nudged(self):
        answer, _, sent = self.run_script([
            reply(content="I think it is fine."),
            reply(call("submit_answer", {"verdict": "nothing_unusual", "explanation": "x"}, "c1")),
        ])
        self.assertEqual(answer["verdict"], "nothing_unusual")
        self.assertEqual(sent[1]["messages"][-1], {"role": "user", "content": model_sql.NUDGE})

    def test_openai_models_use_openai_endpoint_and_key(self):
        sent = []

        def fake_post(url, key, body):
            sent.append((url, key))
            return reply(call("submit_answer", {"verdict": "nothing_unusual", "explanation": "x"}, "c1"))

        env = {"WHYBENCH_MODEL": "gpt-test", "WHYBENCH_EFFORT": "medium", "OPENAI_API_KEY": "ok"}
        task = FakeTask()
        with mock.patch.dict(os.environ, env), mock.patch.object(model_sql, "_post", fake_post):
            model_sql.solve(task)
        self.assertEqual(sent, [("https://api.openai.com/v1/chat/completions", "ok")])
        self.assertEqual(task.info["provider"], "openai")

    def test_budget_reached_asks_for_an_answer_then_gives_up(self):
        big = model_sql.MAX_INPUT_TOKENS
        answer, task, sent = self.run_script([
            reply(call("run_sql", {"sql": "SELECT 1"}, "c1"), prompt_tokens=big),
            reply(call("submit_answer", {"verdict": "nothing_unusual", "explanation": "x"}, "c2")),
        ])
        self.assertEqual(answer["verdict"], "nothing_unusual")
        self.assertEqual(sent[1]["messages"][-1], {"role": "user", "content": model_sql.BUDGET})
        self.assertTrue(task.info["hit_token_budget"])
        with self.assertRaises(RuntimeError):
            self.run_script([
                reply(call("run_sql", {"sql": "SELECT 1"}, "c1"), prompt_tokens=big),
                reply(call("run_sql", {"sql": "SELECT 2"}, "c2")),
            ])

    def test_cached_tokens_and_config_are_recorded(self):
        _, task, _ = self.run_script([reply(call("submit_answer", SUBMIT, "c1"), cached=7)])
        self.assertEqual(task.usage["cached_input_tokens"], 7)
        self.assertEqual(task.info["config_sha256"], model_sql.CONFIG_SHA256)

    def test_settings_are_frozen(self):
        # If this fails, the prompt, tools or a limit changed. That invalidates comparison with
        # every published run: only update FROZEN_CONFIG_SHA256 as a deliberate new method version.
        self.assertEqual(model_sql.CONFIG_SHA256, model_sql.FROZEN_CONFIG_SHA256)
        self.assertEqual((model_sql.MAX_ROWS, model_sql.MAX_CELL, model_sql.MAX_INPUT_TOKENS,
                          model_sql.MAX_TURNS), (200, 80, 400_000, 40))

    def test_query_results_are_capped(self):
        task = FakeTask()
        task.db = FakeDB(rows=[("x" * 200,)] * (model_sql.MAX_ROWS + 10))
        text, failed = model_sql._run_sql(task, "SELECT n")
        body, note = text.split("\n", 1)
        rows = json.loads(body)["rows"]
        self.assertFalse(failed)
        self.assertEqual(len(rows), model_sql.MAX_ROWS)
        self.assertEqual(len(rows[0][0]), model_sql.MAX_CELL + 1)
        self.assertIn(f"{model_sql.MAX_ROWS + 10} rows", note)

    def test_tools_are_the_same_as_for_claude(self):
        names = [t["function"]["name"] for t in model_sql.OPENAI_TOOLS]
        self.assertEqual(names, [t["name"] for t in model_sql.TOOLS])
        self.assertNotIn("additionalProperties", json.dumps(model_sql.OPENAI_TOOLS))


if __name__ == "__main__":
    unittest.main()
