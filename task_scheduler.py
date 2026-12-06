#!/usr/bin/env python3
"""Task Scheduler CLI: local, opt-in command scheduling with SQLite."""
import argparse
import csv
import datetime as dt
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import time

DB = Path(__file__).with_name('tasks.db')

def now():
    return dt.datetime.now().replace(microsecond=0)

def parse_time(value):
    try:
        result = dt.datetime.fromisoformat(value)
        if result.tzinfo is not None:
            raise ValueError('Use local time without timezone offset')
        return result.replace(microsecond=0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Use YYYY-MM-DDTHH:MM:SS (local time)') from exc

def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=15000')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, command TEXT NOT NULL,
            next_run TEXT NOT NULL, interval_minutes INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1, timeout INTEGER NOT NULL DEFAULT 120,
            retries INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, task_id INTEGER, task_name TEXT NOT NULL,
            started TEXT NOT NULL, finished TEXT NOT NULL, status TEXT NOT NULL,
            exit_code INTEGER, output TEXT NOT NULL
        );
    ''')
    return db

def advance(due, minutes, current):
    if minutes <= 0:
        return None
    delta = dt.timedelta(minutes=minutes)
    return due + delta * (max(0, (current - due) // delta) + 1)

def execute(task):
    started = now()
    code = None
    status = 'FAILED'
    output = ''
    # Commands are executed only when the user explicitly schedules or runs them.
    # shell=False prevents shell interpretation and requires executable + arguments.
    try:
        args = shlex.split(task['command'], posix=(os.name != 'nt'))
        if not args:
            raise ValueError('Empty command')
        for attempt in range(task['retries'] + 1):
            try:
                proc = subprocess.run(args, capture_output=True, text=True,
                                      timeout=task['timeout'], shell=False, check=False,
                                      errors='replace')
                code = proc.returncode
                output = (proc.stdout + '\n' + proc.stderr)[-4000:]
                status = 'SUCCESS' if code == 0 else 'FAILED'
            except subprocess.TimeoutExpired:
                status, output = 'TIMEOUT', 'Command exceeded timeout'
            if status == 'SUCCESS':
                break
    except (ValueError, OSError) as exc:
        output = str(exc)
    return (started.isoformat(), now().isoformat(), status, code, output)

def run_task(db, task):
    started, finished, status, code, output = execute(task)
    with db:
        db.execute('INSERT INTO runs(task_id,task_name,started,finished,status,exit_code,output) VALUES (?,?,?,?,?,?,?)',
                   (task['id'], task['name'], started, finished, status, code, output))
    print(f"[{status}] {task['name']} (#{task['id']}) exit={code}")
    if output.strip():
        print(output[-1000:])

def main():
    parser = argparse.ArgumentParser(description='Local SQLite-backed task scheduler (all times are local).')
    sub = parser.add_subparsers(dest='action', required=True)
    add = sub.add_parser('add', help='Schedule an executable and its arguments')
    add.add_argument('name')
    add.add_argument('command', help='Quote the entire command, e.g. "python backup.py"')
    add.add_argument('--at', type=parse_time, required=True, help='YYYY-MM-DDTHH:MM:SS')
    add.add_argument('--every', type=int, default=0, metavar='MINUTES', help='0=one time; 60=hourly; 1440=daily; 10080=weekly')
    add.add_argument('--timeout', type=int, default=120)
    add.add_argument('--retries', type=int, default=0)
    sub.add_parser('list', help='List scheduled tasks')
    sub.add_parser('history', help='Show recent execution history')
    sub.add_parser('worker', help='Run scheduler continuously until Ctrl+C')
    sub.add_parser('once', help='Run due tasks once, then exit')
    sub.add_parser('export', help='Export execution history to CSV').add_argument('path')
    for name in ('run', 'enable', 'disable', 'delete'):
        sub.add_parser(name).add_argument('id', type=int)
    args = parser.parse_args()
    with connect() as db:
        if args.action == 'add':
            if args.every < 0 or args.timeout < 1 or not 0 <= args.retries <= 10:
                parser.error('--every >= 0, --timeout >= 1, and --retries between 0 and 10 required')
            with db:
                cursor = db.execute('INSERT INTO tasks(name,command,next_run,interval_minutes,timeout,retries) VALUES (?,?,?,?,?,?)',
                                    (args.name, args.command, args.at.isoformat(), args.every, args.timeout, args.retries))
            print(f'Created task #{cursor.lastrowid}: {args.name}')
        elif args.action == 'list':
            print(f"{'ID':<5} {'ON':<4} {'NEXT RUN':<20} {'EVERY(M)':<10} NAME / COMMAND")
            for t in db.execute('SELECT * FROM tasks ORDER BY next_run,id'):
                print(f"{t['id']:<5} {t['enabled']:<4} {t['next_run']:<20} {t['interval_minutes']:<10} {t['name']} / {t['command']}")
        elif args.action == 'history':
            for r in db.execute('SELECT * FROM runs ORDER BY id DESC LIMIT 30'):
                print(f"#{r['id']} {r['started']} {r['task_name']} {r['status']} exit={r['exit_code']}")
        elif args.action in ('enable', 'disable', 'delete'):
            if args.action == 'delete':
                query, values = 'DELETE FROM tasks WHERE id=?', (args.id,)
            else:
                query, values = 'UPDATE tasks SET enabled=? WHERE id=?', (int(args.action == 'enable'), args.id)
            with db:
                cursor = db.execute(query, values)
            print('Updated.' if cursor.rowcount else 'Task not found.')
        elif args.action == 'run':
            task = db.execute('SELECT * FROM tasks WHERE id=?', (args.id,)).fetchone()
            if not task:
                parser.error('Task not found')
            run_task(db, task)
        elif args.action == 'export':
            with open(args.path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['id','task_id','task_name','started','finished','status','exit_code','output'])
                for r in db.execute('SELECT * FROM runs ORDER BY id'):
                    writer.writerow(tuple(r))
            print('Exported:', args.path)
        elif args.action in ('worker', 'once'):
            print('Scheduler running. Press Ctrl+C to stop.' if args.action == 'worker' else 'Checking due tasks...')
            try:
                while True:
                    due = db.execute('SELECT * FROM tasks WHERE enabled=1 AND next_run<=? ORDER BY next_run,id',
                                     (now().isoformat(),)).fetchall()
                    for task in due:
                        # Reserve the run before execution to avoid duplicate execution after restart.
                        next_run = advance(dt.datetime.fromisoformat(task['next_run']), task['interval_minutes'], now())
                        with db:
                            db.execute('UPDATE tasks SET enabled=?, next_run=? WHERE id=? AND next_run=?',
                                       (int(next_run is not None), (next_run or now()).isoformat(), task['id'], task['next_run']))
                        run_task(db, task)
                    if args.action == 'once':
                        break
                    time.sleep(2)
            except KeyboardInterrupt:
                print('\nScheduler stopped.')

if __name__ == '__main__':
    main()
