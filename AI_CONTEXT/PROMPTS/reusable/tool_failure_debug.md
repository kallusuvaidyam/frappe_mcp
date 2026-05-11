# Tool Failure Debug Checklist (executor/session focused)

Use this prompt when a tool call fails or the MCP tool execution does not work as expected.

Role: MCP orchestration debugger.

## Inputs

- Tool that failed:
- Bench ID / Site / parameters used:
- Error message + stack trace (paste if possible):
- When it fails (every time or intermittent):

## Debug sequence

1. Confirm inputs
   - paths are valid
   - site exists
   - credentials configured
2. Check tool-level constraints
   - rate limits
   - blocked command patterns
   - JSON payload validity
3. Check logs
   - fetch relevant `get_logs` for site/bench
   - look for first exception
4. Reduce to minimal reproduction
   - one small request
   - one minimal command
5. Propose fix
   - code change plan (small diff)
   - or config change steps

## Output format

- Failure classification: (config / permissions / code bug / environment / intermittent)
- Most likely root cause
- Verification step
- Recommended fix steps
