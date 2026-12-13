import json
import re
import secrets
import sqlite3
import time


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, active INTEGER);
            CREATE TABLE IF NOT EXISTS packs (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
                name TEXT UNIQUE NOT NULL, created INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
                pack_id INTEGER NOT NULL, media TEXT NOT NULL, caption TEXT NOT NULL,
                uploaded TEXT, format TEXT, note TEXT DEFAULT '', state TEXT DEFAULT 'pending',
                attempts INTEGER DEFAULT 0, retry_at REAL DEFAULT 0, error TEXT,
                created_at REAL NOT NULL);
        ''')
        self.db.commit()

    def offset(self):
        row = self.db.execute("SELECT value FROM meta WHERE key='offset'").fetchone()
        return int(row[0]) if row else 0

    def acknowledge(self, offset):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('offset', ?)", (str(offset),))

    def new_pack(self, uid, title, username):
        title = title.strip()
        if not 1 <= len(title) <= 64:
            raise ValueError('Sticker pack titles must be between 1 and 64 characters.')
        if not re.fullmatch(r'[A-Za-z0-9_]{5,32}', username):
            raise ValueError('Invalid bot username.')
        name = f's{secrets.token_hex(7)}_by_{username}'
        with self.db:
            cursor = self.db.execute('INSERT INTO packs(user_id,title,name) VALUES (?,?,?)',
                                     (uid, title[:64], name))
            self.db.execute('INSERT OR REPLACE INTO users VALUES (?,?)', (uid, cursor.lastrowid))
        return self.pack(cursor.lastrowid)

    def pack(self, pack_id):
        return self.db.execute('SELECT * FROM packs WHERE id=?', (pack_id,)).fetchone()

    def active(self, uid):
        return self.db.execute('SELECT packs.* FROM packs JOIN users ON packs.id=users.active WHERE users.id=?',
                               (uid,)).fetchone()

    def select(self, uid, pack_id):
        pack = self.pack(pack_id)
        if not pack or pack['user_id'] != uid:
            return None
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO users VALUES (?,?)', (uid, pack_id))
        return pack

    def packs(self, uid):
        return self.db.execute('SELECT * FROM packs WHERE user_id=? ORDER BY id DESC', (uid,)).fetchall()

    def enqueue(self, update_id, uid, chat_id, pack_id, media, caption):
        with self.db:
            cursor = self.db.execute('''INSERT OR IGNORE INTO jobs
                (id,user_id,chat_id,pack_id,media,caption,created_at) VALUES (?,?,?,?,?,?,?)''',
                (update_id, uid, chat_id, pack_id, json.dumps(media), caption, time.time()))
        return bool(cursor.rowcount)

    def next_job(self):
        # Keep ordering per user when an earlier job is waiting for network recovery.
        return self.db.execute('''SELECT * FROM jobs j WHERE state='pending' AND retry_at<=?
            AND NOT EXISTS (SELECT 1 FROM jobs earlier WHERE earlier.user_id=j.user_id
                            AND earlier.state='pending' AND earlier.id<j.id)
            ORDER BY id LIMIT 1''', (time.time(),)).fetchone()

    def update_job(self, job_id, **values):
        allowed = {'uploaded', 'format', 'note', 'state', 'attempts', 'retry_at', 'error', 'pack_id'}
        if not values.keys() <= allowed:
            raise ValueError('Invalid job field')
        with self.db:
            self.db.execute('UPDATE jobs SET ' + ','.join(f'{k}=?' for k in values) + ' WHERE id=?',
                            (*values.values(), job_id))

    def mark_created(self, pack_id):
        with self.db:
            self.db.execute('UPDATE packs SET created=1 WHERE id=?', (pack_id,))

    def rename_pack(self, pack_id, title):
        with self.db:
            self.db.execute('UPDATE packs SET title=? WHERE id=?', (title, pack_id))
        return self.pack(pack_id)

    def rollover(self, pack_id, username):
        pack = self.pack(pack_id)
        active = self.active(pack['user_id'])
        next_pack = self.new_pack(pack['user_id'], (pack['title'][:56] + ' · extra'), username)
        # Reroute the already queued files for a full pack as well.
        with self.db:
            self.db.execute("UPDATE jobs SET pack_id=? WHERE pack_id=? AND state='pending'",
                            (next_pack['id'], pack_id))
        if active and active['id'] != pack_id:
            self.select(pack['user_id'], active['id'])
        return next_pack

    def cleanup(self):
        with self.db:
            # Retain only work that still needs processing; never archive shared media IDs/captions.
            self.db.execute("DELETE FROM jobs WHERE state!='pending'")
