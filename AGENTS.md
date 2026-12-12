# Workspace Agent Rules (`JeffAutomation`)

## Git & GitHub Command Shapes (Keep Prefix Approvals Intact)

This project has user-approved command prefixes for `git add`, `git commit`, `git pull`, `git push`, and GitHub item operations (`scripts/gh_item.py`). Antigravity only auto-approves commands when they strictly match the binary + subcommand prefix without shell chaining or dynamic expansion.

Follow these rules whenever running `git` or GitHub operations:

1. **One Standalone Command Per `run_command` Call (Never Chain Unsandboxed Commands)**
   - On Windows, the terminal sandbox write-protects `.git/` (`Unable to create .git/index.lock: Permission denied`), so mutating git commands (`git add`, `git commit`, `git pull`, `git push`, `git switch`, `git tag`) as well as `.venv/Scripts/python.exe scripts/gh_item.py ...` must run outside the sandbox (`BypassSandbox: true`).
   - Run **each** of those commands as its own **single, standalone** `run_command` call.
   - **Never** combine them with `;`, `&&`, `||`, `|`, or multi-line scripts (e.g., never run `git add -A; git commit -m '...'; git push` in one call).
   - When creating or closing multiple GitHub issues, invoke separate standalone `run_command` calls (you may call them in parallel in the same turn) rather than chaining them with `;`.

2. **Keep Read-Only Git Operations Inside the Sandbox**
   - Run read-only git commands (`git status`, `git diff`, `git log`, `git show`, `git remote -v`) inside the sandbox (`BypassSandbox: false`) so they auto-execute without needing unsandboxed approval.

3. **Preserve Exact Command Prefixes & Avoid Shell Expansions**
   - **Never** prefix commands with `cd`, `Set-Location`, or `git -C ...`; rely on the default workspace working directory (`c:\Code\JeffAutomation`).
   - **Never** use command substitutions (`$(...)`), PowerShell backticks (`` ` ``), here-strings (`@'...'@`), or `$VAR` expansions in `git` or `gh_item.py` commands.
   - For `git commit`, always use a single-line single-quoted literal (`git commit -m 'Short summary'`), or write multi-line messages to `scratch/commit.txt` via `write_file` and run `git commit -F C:/path/to/scratch/commit.txt`.

4. **Use `scripts/gh_item.py` for GitHub Issues, PRs, and Releases**
   - `gh` (GitHub CLI) is **not** installed on this machine. Do **not** run inline `python -c` or `Invoke-RestMethod` scripts against `api.github.com`.
   - Always invoke the project helper using exact forward-slash paths:
     `.venv/Scripts/python.exe scripts/gh_item.py ...`
   - For multi-line Markdown issue bodies, PR descriptions, or release notes, first write the Markdown file to your conversation `scratch/` directory using `write_file`, then pass `--body-file` (or `--notes-file`) with forward slashes:
     - **Create Issue**:
       `.venv/Scripts/python.exe scripts/gh_item.py issue create --title 'Short literal title' --body-file C:/path/to/scratch/issue.md`
     - **List / Comment / Close Issue**:
       `.venv/Scripts/python.exe scripts/gh_item.py issue list`
       `.venv/Scripts/python.exe scripts/gh_item.py issue comment 27 --body-file C:/path/to/scratch/comment.md`
       `.venv/Scripts/python.exe scripts/gh_item.py issue close 27`
     - **Create Pull Request**:
       `.venv/Scripts/python.exe scripts/gh_item.py pr create --title 'Short literal title' --body-file C:/path/to/scratch/pr.md --base main`
     - **Create Release (with optional assets)**:
       `.venv/Scripts/python.exe scripts/gh_item.py release create v1.0.3 dist/JeffAutomation-OptiPlex.zip --title 'Release v1.0.3' --notes-file C:/path/to/scratch/notes.md`
