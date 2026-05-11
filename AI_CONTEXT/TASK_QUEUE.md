# Task Queue

## Bench Setup Requirements Feature

Status:
TODO

Goal:
Automatically setup all required dependencies for any bench environments.

Requirements:

- detect OS
- verify python version
- verify node version
- verify yarn/npm
- check docker
- install missing dependencies
- validate frappe compatibility

Potential Files:

- tools/bench_ops.py
- tools/executor.py

Future Improvements:

- interactive setup mode
- auto-fix environment issues
- dependency caching
- desktop control still unstable on Wayland

Priority:
High
