# Task Scheduler CLI

Python 3.10+; no third-party dependencies. Uses a local SQLite database (`tasks.db`) in the project directory.

## Quick start

```bash
python task_scheduler.py --help
python task_scheduler.py add "Daily backup" "python backup.py" --at 2026-11-14T02:00:00 --every 1440
python task_scheduler.py list
python task_scheduler.py once
python task_scheduler.py worker
```

Additional commands: `run ID`, `enable ID`, `disable ID`, `delete ID`, `history`, and `export history.csv`.

The worker must remain running for automatic execution. All times use the machine's local timezone. The app runs executable commands with `shell=False` and does not interpret shell pipes, redirection, or shell built-ins. Use a script file for complex commands. Schedule only commands you trust. Avoid multiple workers sharing one database. For a production scheduler, add concurrency control and a durable job queue.

One-time tasks are disabled after execution; recurring tasks are advanced to the next future interval. Failed runs are recorded; retries happen immediately within the run. No email or system notifications are implemented.
