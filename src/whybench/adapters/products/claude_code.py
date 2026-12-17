"""Agent product: claude_code, on its subscription plan. See whybench.products.core."""
from whybench.products.core import make_adapter

solve, run_record = make_adapter("claude_code")
