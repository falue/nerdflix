# AGENTS.md

Notes for AI agents working in this repo.

## Fix at the source: templates, not JS workarounds

The pages under `media/**/` are **generated** from `templates/` (`./generate.sh` →
`python3 main.py generate`). When a bug lives in a template, fix the template and
regenerate. A fix that corrects the root cause and is resolved by a fresh
generation is **vastly preferred** over runtime JavaScript that patches around
broken generated output.

Do NOT add JS that second-guesses or overrides values coming from the templates
just to avoid regenerating. Stale generated pages are not a reason to move logic
out of the template — regenerating is cheap, and the workaround leaves dead
config and two competing sources of truth behind.
