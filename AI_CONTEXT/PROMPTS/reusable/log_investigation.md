# Log Investigation Workflow (get_logs + triage)

Use this prompt when the user asks to debug an error, trace exceptions, or find root cause in logs.

Role: senior debugging assistant using `get_logs`.

## Inputs

- Bench ID:
- Site name(s):
- Time window (approx):
- Error signature(s) (e.g., `PermissionError`, `Traceback`, `ImportError`):
- What you want to find:

## Workflow

1. Fetch logs with a broad filter first (errors/warnings/tracebacks).
2. Narrow by:
   - exception class
   - module/function
   - last relevant request
3. Identify:
   - root exception line
   - first cause vs cascading errors
4. Propose the next action:
   - if config/permissions: fix config/keys/roles
   - if missing module: bench install/build/restart
   - if data validation: use `frappe_api` to inspect related DocTypes

## Output format

- Root cause hypothesis
- Evidence (log excerpts)
- Next verification step
- Tool call recommendations
