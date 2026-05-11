# Reusable Advanced Prompt Pack (Frappe MCP)

Use these prompts by copy/paste into Claude (or other agent) as your system/user instruction block.

## Quick selection

- **To ask for data/actions safely (DocTypes/ERP data):**
  - `frappe_api_doctrine.md`

- **To run bench commands safely (migrate/build/restart/bulk scripts):**
  - `bench_execute_strategy.md`

- **To investigate errors using logs:**
  - `log_investigation.md`

- **When a tool call fails (executor/session/tool debugging checklist):**
  - `tool_failure_debug.md`

- **When you want code changes (implementation plan request format):**
  - `mcp_project_change_request.md`

- **Always-on safety + secrets + unsafe command blocking reminder:**
  - `safety_and_secrets.md`

- **Generic workflow template (Role/Goal/Constraints/Steps/Output):**
  - `general_agent_workflow.md`

## Usage tips

1. Start with `safety_and_secrets.md` + `general_agent_workflow.md` for most tasks.
2. Add one domain-specific prompt (frappe_api/bench/logs/tool_debug) based on the task type.
3. Include your requested bench/site/tool parameters in the “Inputs” section of the relevant prompt.
