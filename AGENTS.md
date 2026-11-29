# AGENTS.md

Notes for AI agents working in this repo.

## Fix at the source: templates, not JS workarounds

All pages are **rendered on request** from `templates/` by `main.py`
(`HTMLGenerator.render_page`), from the library kept in memory. Rendered pages are
cached until the next library build, so after a template change use "Update
library" (or restart). When a bug lives in a template, fix the template. A fix that
corrects the root cause is **vastly preferred** over runtime JavaScript that patches
around broken output.

Do NOT add JS that second-guesses or overrides values coming from the templates.
The workaround leaves dead config and two competing sources of truth behind.
