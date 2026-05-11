# Architecture

## Core Layers

1. MCP Entry Layer

- main.py
- session.py

2. Tool Execution Layer

- executor.py
- tool registry

3. Memory Layer

- memory_manager.py
- sqlite memory db

4. Automation Layer

- playwright_browser.py
- desktop_control.py

5. ERPNext Layer

- frappe_api.py
- bench_ops.py

## Design Principles

- tools are isolated
- stateless execution preferred
- memory stored separately
- reusable automation modules
