---
paths:
  - "**/*.md"
  - "**/*.txt"
  - "**/*.tex"
---

# Line breaks in prose files

In files that are entirely prose, follow the file's own line breaks: in a hard-wrapped file, wrap new text at the same width; in a file with one line per paragraph, do the same. For a new file, follow the repository: `.editorconfig` `max_line_length`, Prettier's `proseWrap`, a markdownlint `MD013` setting, or the other tracked prose files. Only when none of these decides, put each paragraph on one line, since some renderers honour the newlines. Never reflow lines you were not asked to change.
