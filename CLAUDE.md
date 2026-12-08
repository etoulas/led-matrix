# CLAUDE.md

@AGENTS.md

## Claude Code specifics

- `./deploy.sh` uses `ssh`/`rsync` to the Pi. If SSH is blocked for Claude in this
  environment (the user's global hook `~/.claude/hooks/block-ssh.sh` does that), **do not call
  `deploy.sh` or wrap ssh in any other way**. That would bypass the block. Ask the user to run it
  with the `!` prefix instead (e.g. `! ./deploy.sh logs 50`) so the output lands in the conversation.
- Before asking the user to look at the panel, check your work with
  `uv run scripts/snapshot.py <plugin> --at … -o <scratchpad>/x.png` and open the PNG yourself.
