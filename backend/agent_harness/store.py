import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..planner.scenarios import ROOT


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def store_path():
    return Path(os.getenv('AGENT_HARNESS_DB') or ROOT / 'data/agent_harness/history.sqlite3')


class RunStore:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, kind TEXT, status TEXT, created TEXT, updated TEXT, snapshot TEXT, result TEXT)')
        return db

    def reserve(self, items):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            busy = db.execute("SELECT count(*) FROM runs WHERE kind='run' AND status IN ('queued','running')").fetchone()[0]
            requested = sum(item['kind'] == 'run' for item in items)
            if busy + requested > 6:
                raise ValueError('最多同时保留6个待运行实验，请等待当前实验结束')
            for item in items:
                db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?)',
                    (item['id'], item['kind'], 'queued', item['created_at'], item['created_at'],
                     json.dumps(item['snapshot'], ensure_ascii=False, allow_nan=False),
                     json.dumps(item['result'], ensure_ascii=False, allow_nan=False)))
            db.commit()
        finally:
            db.close()

    def update(self, id_, status, result):
        db = self.connect()
        try:
            with db:
                db.execute('UPDATE runs SET status=?,updated=?,result=? WHERE id=?',
                    (status, now(), json.dumps(result, ensure_ascii=False, allow_nan=False), id_))
        finally:
            db.close()

    def get(self, id_):
        db = self.connect()
        try:
            row = db.execute('SELECT * FROM runs WHERE id=?', (id_,)).fetchone()
            if not row:
                raise KeyError(id_)
            return {'id': row['id'], 'kind': row['kind'], 'status': row['status'],
                    'created_at': row['created'], 'updated_at': row['updated'],
                    'snapshot': json.loads(row['snapshot']), 'result': json.loads(row['result']), 'execution_allowed': False}
        finally:
            db.close()

    def recent(self):
        db = self.connect()
        try:
            rows = [dict(row) for row in db.execute('SELECT id,kind,status,created,updated,result FROM runs ORDER BY created DESC LIMIT 30')]
            for row in rows:
                result = json.loads(row.pop('result'))
                if row['kind'] == 'comparison':
                    statuses = [db.execute('SELECT status FROM runs WHERE id=?', (id_,)).fetchone()[0]
                                for id_ in result['run_ids']]
                    terminal = {'completed', 'partial_failed', 'failed', 'interrupted'}
                    row['status'] = 'completed' if all(s in terminal for s in statuses) else 'running'
            return rows
        finally:
            db.close()

    def recover(self):
        db = self.connect()
        try:
            with db:
                db.execute("UPDATE runs SET status='interrupted',updated=? WHERE kind='run' AND status IN ('queued','running')", (now(),))
        finally:
            db.close()


def run_item(snapshot, result, kind='run'):
    return {'id': ('run_' if kind == 'run' else 'cmp_') + uuid.uuid4().hex,
            'kind': kind, 'created_at': now(), 'snapshot': snapshot, 'result': result}
