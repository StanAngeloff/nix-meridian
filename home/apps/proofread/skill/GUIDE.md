`proofread FILE` checks a file for grammar mistakes and AI-writing tells.
It prints one finding per line: position, level, `grammar` or `slop`, the rule, its message and the flagged text, with the fix for grammar.
Exit status 0 means nothing at warning level or above, 1 means findings, 2 means it failed.

How to act on the findings:

- A `grammar` finding is a mistake. Fix it, unless the wording is deliberate: a name, a quotation, code.
- A `slop` finding is a signal of canned or vague writing. Rewrite the flagged sentence so it says something specific, and keep the facts, the terms and the writer's voice. If the sentence is already specific, leave it.
- Run proofread once, fix what deserves fixing, run it once more to confirm, then stop. Never more than two rounds of edits; a clean run is not the goal.
- Don't add `--level info`: info findings are weak signals and not worth an edit.
- A finding is a writing signal, not proof that an AI wrote the text. Never describe it as one.
