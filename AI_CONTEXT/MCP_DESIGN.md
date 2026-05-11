# MCP Design

## Execution Flow

User Prompt
↓
Agent Router
↓
Tool Resolver
↓
Executor
↓
Response Formatter

## Tool Philosophy

Every tool:

- should be atomic
- should avoid side effects when possible

## Safety

- no unrestricted shell execution
- validate paths
- validate bench commands
