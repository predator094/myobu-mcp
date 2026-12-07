# Context note template

Use these sections in `context_markdown`. Skip a section only if it truly has
nothing; write "none" rather than leaving the reader guessing.

```markdown
## Goal
What the user is trying to achieve and why, in 2-4 sentences. Include the
definition of done if one was agreed.

## Current state
What exists now: what is built, what works, what is broken. Branch name and
last commit if in a repo. Test status with the command used.

## Decisions and why
- Decision: reason (and the alternative that was rejected).
Include choices the user made explicitly, so the next session does not re-ask.

## Key files
| Path | Role |
| --- | --- |
| src/api/client.ts | HTTP client; retry logic added this session |
Mark which files are attached to the bundle.

## Open questions
Things still undecided or unknown, and who decides them.

## Next steps
1. The very next concrete action.
2. ...

## Gotchas
Traps found the hard way: wrong assumptions, flaky commands, environment
quirks, things that look broken but are fine.
```

Tips:
- Write for a capable reader with zero context. Name things; avoid "it", "the fix".
- Quote exact errors and commands in code blocks.
- Prefer facts over narrative: what is true now, not the story of the session.
