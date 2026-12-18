"""Agent product: gemini_cli, on its subscription plan. See whybench.products.core."""
from whybench.products.core import make_adapter

solve, run_record = make_adapter("gemini_cli")
