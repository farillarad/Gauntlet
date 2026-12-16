---
name: learn
description: Record a correction or lesson in docs/LEARNINGS.md. Use when Farill says "/learn ..." or corrects how you work.
argument-hint: [lesson]
---
Add one line to `docs/LEARNINGS.md`: `- <today, YYYY-MM-DD>: <the lesson as an imperative rule> (<why>)`.
The lesson is: $ARGUMENTS. If that's empty, use the correction Farill just made.

- If an existing line says the same thing, update that line instead of adding a new one.
- Keep the file under 40 lines. If it would go over, merge similar lines or drop the oldest one-off ones.
- If the lesson is permanent and applies to every task, propose moving it into `CLAUDE.local.md` instead.

Reply with only the line you added or changed.
