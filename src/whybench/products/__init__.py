"""Agent products on their subscription plans: Claude Code, Codex CLI and Gemini CLI.

`whybench products setup | run | status | report` (products/cli.py) is the whole workflow;
`core.py` is how one task is answered; the adapters in `whybench/adapters/products/` let
`whybench run --system claude_code` work like any other system.
"""
