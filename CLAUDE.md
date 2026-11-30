# CLAUDE.md

Project rules for Claude Code. Also follow the rules in [vibe-context/AGENTS.md](vibe-context/AGENTS.md), [vibe-context/coding-conventions.md](vibe-context/coding-conventions.md) and [vibe-context/development-best-practices.md](vibe-context/development-best-practices.md).

## Code comments

- Make code self-documenting where possible: descriptive names, small well-named functions, and named constants instead of magic values.
- Don't add line comments that restate what the code does, number steps (`// Step 3: ...`) or divide a file into sections.
- Use a comment only to explain *why*: a constraint, a workaround or a deliberate trade-off that the code can't show by itself.
- Docstrings on functions are still expected (coding conventions, rule 1).

## Tooling

- The Node.js version for the repo is in [.nvmrc](.nvmrc). Run `nvm use` from the repo root, and reference it in CI with `node-version-file: .nvmrc` instead of hard-coding a version.
