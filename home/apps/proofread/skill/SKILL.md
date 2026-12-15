---
name: proofread
description: Proofread text you wrote before it goes to other people, such as a pull request description or comment, a Shortcut story comment, a GitHub issue comment, a Slack message or documentation. Checks grammar and AI-writing tells, in a fork.
---

# Proofread

Proofreading happens in a fork, never in this conversation.

1. Make sure the text is saved in a file.
2. Start a fork with the Agent tool, subagent_type "fork", and this prompt with FILE filled in:
   "Proofread FILE. First read GUIDE.md in the proofread skill's base directory and follow it. Edit only FILE: change no other file, run nothing but proofread, and don't carry on with any other work from this conversation. When done, reply with one line per finding you left and why, or 'No findings left.', then stop."
3. Wait for the fork's reply. Don't run proofread yourself and don't re-check the fork's edits: the file as the fork left it is the final text.
