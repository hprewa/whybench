# Real quiet weeks in the post split, checked by hand

A real week is used as a quiet task only if it passes an outlier check (SPEC.md, Tracks). That check can miss a real cause, so every such week used in reported results is read by a person. For each: look at the largest segment moves below, search the public record for the week, and decide.

- **keep**: nothing visible; the week stays a quiet task.
- **drop**: a real cause is visible or likely; add `{"action": "drop"}` for the task to `results/post/RELABELS.json`.
- **relabel**: the cause is clear enough to grade; add `{"action": "relabel", "truth": {...}}`.

The post split has no real quiet weeks: every task in it is synthetic, with exact truth. Nothing to check until real-data tasks are added.
