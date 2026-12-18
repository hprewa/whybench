# Sample product outputs

One answered task per product, in the output format whybench reads:

- `claude_code.jsonl`: Claude Code `-p --output-format stream-json --verbose`
- `codex.jsonl`: Codex CLI `exec --json`; the reply itself is in `codex_last_message.txt` (`--output-last-message`)
- `gemini_cli.jsonl`: Gemini CLI `--output-format stream-json`
- `antigravity.jsonl`: Antigravity CLI `-p --output-format stream-json`. Only the event names
  (`init`, `step_update`, `result`) and some result fields (`status`, `finished_reason`,
  `denied_actions`, `conversation_id`) are documented; the reply, token and model fields here are
  a guess, which the parser reads loosely. Check this sample first after the first real run.

`__REPLY__` stands for the agent's reply. The event shapes follow each CLI's documentation and
source (Claude Code 2.1.351, Codex CLI 0.178.0, Gemini CLI 0.74.0, Antigravity CLI 1.6.0). They were not captured from
a logged-in run, because no plan was logged in where they were written. Replace them with real
transcripts from `~/.whybench/products/transcripts/` after the first real run, and run the
tests again.
