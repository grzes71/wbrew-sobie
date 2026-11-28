---
description: Stage and commit recent changes using Conventional Commits in English
---

Commit the recently made changes to git atomically:

1. **Inspect Changes**:
   Check the working tree with `git status` (and `git diff` if needed).
   - If there are no staged or unstaged changes to commit, inform the user and stop.

2. **Formulate Commit Message (Conventional Commits ONLY)**:
   Formulate a concise imperative commit message in English adhering to **Conventional Commits** based on the current changes (and the latest `HISTORY.md` entry if relevant):
   - Structure: `<type>(<scope>): <concise imperative description in English>` (scope is optional)
   - Allowed types: `feat`, `fix`, `refactor`, `perf`, `docs`, `test`, `chore`, `ci`, `build` (append `!` for breaking changes)

3. **Stage and Commit**:
   ```bash
   git add .
   git commit -m "<type>(<optional-scope>): <concise description in English>"
   ```

4. **Confirm**:
   Report the active branch, commit hash (`git rev-parse --short HEAD`), and commit message to the user.