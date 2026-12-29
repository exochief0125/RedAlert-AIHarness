"""Per-run SQLite mailbox. Only user messages and public replies are conversation."""
import json
import sqlite3
import time
import uuid

SCHEMA="""
CREATE TABLE IF NOT EXISTS strategy_versions(
 sid TEXT, version INTEGER, frame INTEGER, body TEXT, PRIMARY KEY(sid,version));
CREATE TABLE IF NOT EXISTS tasks(
 sid TEXT, mid INTEGER, frame INTEGER, state TEXT, goal TEXT, PRIMARY KEY(sid,mid,frame));
CREATE TABLE IF NOT EXISTS requests(
 id INTEGER PRIMARY KEY, sid TEXT NOT NULL, frame INTEGER, kind TEXT, body BLOB);
CREATE INDEX IF NOT EXISTS requests_sid ON requests(sid,id);
CREATE TABLE IF NOT EXISTS memory_view(sid TEXT PRIMARY KEY, frame INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS channel(
 id INTEGER PRIMARY KEY CHECK(id=1), sid TEXT NOT NULL, panel TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT NOT NULL, role TEXT NOT NULL,
 body TEXT NOT NULL, stamp REAL NOT NULL, frame INTEGER, nonce TEXT NOT NULL,
 seen INTEGER, parent INTEGER, UNIQUE(sid,nonce));
CREATE INDEX IF NOT EXISTS msg_session ON messages(sid,id);
CREATE TABLE IF NOT EXISTS handoffs(
 sid TEXT, mid INTEGER, frame INTEGER, body TEXT NOT NULL, applied INTEGER,
 PRIMARY KEY(sid,mid));
CREATE TABLE IF NOT EXISTS compacts(
 sid TEXT NOT NULL, upto INTEGER NOT NULL, summary TEXT NOT NULL,
 tokens INTEGER NOT NULL, stamp REAL NOT NULL, PRIMARY KEY(sid,upto));
CREATE TABLE IF NOT EXISTS activity(
 id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, frame INTEGER, kind TEXT, body TEXT);
CREATE INDEX IF NOT EXISTS act_session ON activity(sid,id);
"""
class Store:
    def __init__(self,wd):
        self.db=sqlite3.connect(wd/'chat.sqlite3',timeout=.15)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def bind(self,sid):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO channel VALUES(1,?,'{}')",(sid,))

    def panel(self):
        row=self.db.execute('SELECT sid,panel FROM channel WHERE id=1').fetchone()
        return (row[0],json.loads(row[1])) if row else (None,{})

    def publish(self,sid,panel,events):
        with self.db:
            self.db.execute('UPDATE channel SET panel=? WHERE sid=?',(json.dumps(panel,ensure_ascii=False),sid))
            self.db.executemany('INSERT INTO activity(sid,frame,kind,body) VALUES(?,?,?,?)',
                                [(sid,*event) for event in events])

    def save_strategy(self,sid,report):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO strategy_versions VALUES(?,?,?,?)',
                (sid,report['版本'],report['观测帧'],json.dumps(report,ensure_ascii=False)))

    def strategies(self,sid,offset=0):
        row=self.db.execute('SELECT body FROM strategy_versions WHERE sid=? ORDER BY version DESC LIMIT 1 OFFSET ?',
                            (sid,offset)).fetchone()
        return json.loads(row[0]) if row else None

    def actions(self,sid,limit=100):
        return self.db.execute('SELECT frame,kind,body FROM activity WHERE sid=? ORDER BY id DESC LIMIT ?',
                               (sid,limit)).fetchall()[::-1]

    def post(self,sid,text,frame,nonce=None):
        text=text.strip()
        if not text or len(text)>1500:
            raise ValueError('每条请输入 1 至 1500 个字符，可分多条发送')
        with self.db:
            cur=self.db.execute("""INSERT OR IGNORE INTO messages(sid,role,body,stamp,frame,nonce)
                SELECT sid,'玩家',?,?,?,? FROM channel WHERE sid=?""",
                (text,time.time(),frame,nonce or uuid.uuid4().hex,sid))
            if not cur.rowcount and self.panel()[0]!=sid:
                raise ValueError('对局已切换，请重新发送')
            if cur.rowcount:
                return cur.lastrowid
            return self.db.execute('SELECT id FROM messages WHERE sid=? AND nonce=?',(sid,nonce)).fetchone()[0]

    def latest(self,sid):
        return self.db.execute('SELECT coalesce(max(id),0) FROM messages WHERE sid=?',(sid,)).fetchone()[0]

    def unread(self,sid):
        return self.db.execute("SELECT max(id) FROM messages WHERE sid=? AND role='玩家' AND seen IS NULL",
                               (sid,)).fetchone()[0] or 0

    def pending_ids(self,sid,upto):
        rows=self.db.execute("""SELECT id FROM messages WHERE sid=? AND id<=?
            AND role='玩家' AND seen IS NULL ORDER BY id""",(sid,upto))
        return [i for i, in rows]

    def rows(self,sid,after=0,upto=None):
        return self.db.execute("""SELECT id,role,body,seen,frame,parent FROM messages
            WHERE sid=? AND id>? AND id<=? ORDER BY id""",(sid,after,upto if upto is not None else self.latest(sid))).fetchall()

    def complete(self,sid,upto,frame,reply,skip=0,*,parent=None):
        # A message arriving during generation must stay pending for the next decision.
        with self.db:
            self.db.execute("""UPDATE messages SET seen=? WHERE sid=? AND role='玩家' AND
                id<=? AND id>? AND seen IS NULL AND sid=(SELECT sid FROM channel WHERE id=1)""",(frame,sid,upto,skip))
            if reply:
                self.db.execute("""INSERT OR IGNORE INTO messages(sid,role,body,stamp,frame,nonce,parent)
                    SELECT sid,'AI',?,?,?,?,? FROM channel WHERE sid=?""",
                    (reply,time.time(),frame,'reply-'+str(frame),upto if parent is None else parent,sid))

    def deliver(self,sid,ids,frame,reply,brief):
        """Commit one completed chat stream atomically, never by simulation frame."""
        if not ids or not reply.strip():
            return False
        parent=ids[-1]
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.panel()[0]!=sid or self.pending_ids(sid,parent)!=ids:
                return False
            self.db.execute("""INSERT INTO messages(sid,role,body,stamp,frame,nonce,parent)
                VALUES(?,'AI',?,?,?,?,?)""",(sid,reply,time.time(),frame,'dialog-'+str(parent),parent))
            self.db.executemany("UPDATE messages SET seen=? WHERE sid=? AND id=? AND role='玩家'",
                                [(frame,sid,i) for i in ids])
            if brief:
                self.db.execute('INSERT INTO handoffs(sid,mid,frame,body) VALUES(?,?,?,?)',
                                (sid,parent,frame,brief))
        return True

    def agreements(self,sid):
        # Old agreements live on in the active task list. Never replay every
        # conversation as fresh commands. Use a different cursor for tactics.
        return self.db.execute("""SELECT mid,frame,body FROM handoffs
            WHERE sid=? AND applied IS NULL ORDER BY mid LIMIT 8""",(sid,)).fetchall()

    def applied(self,sid,ids,frame):
        with self.db:
            self.db.executemany("UPDATE handoffs SET applied=? WHERE sid=? AND mid=? AND applied IS NULL",
                                [(frame,sid,i) for i in ids])

    def summary(self,sid):
        return self.db.execute('SELECT upto,summary,tokens FROM compacts WHERE sid=? ORDER BY upto DESC LIMIT 1',
                               (sid,)).fetchone() or (0,'',0)

    def compact(self,sid,previous,upto,summary,count):
        if not summary.strip() or not 0<count<=1000 or upto<=previous:
            raise ValueError('摘要无效')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.panel()[0]!=sid or self.summary(sid)[0]!=previous or self.latest(sid)<upto:
                raise ValueError('会话已更新')
            self.db.execute('INSERT INTO compacts VALUES(?,?,?,?,?)',(sid,upto,summary,count,time.time()))


def archived_chat(wd,obs):
    # Read only the prefix and revision used by this historical request.
    sid=obs.get('chat_sid')
    end=obs.get('chat_upto',0)
    if not sid or not end:
        return None
    from contextlib import closing
    from chat_compact import payload
    path=(wd/'chat.sqlite3').resolve()
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        prev,gap=obs.get('chat_summary',0),obs.get('chat_gap',0)
        summary=''
        if prev:
            row=db.execute('SELECT summary FROM compacts WHERE sid=? AND upto=?',(sid,prev)).fetchone()
            if not row:
                return None
            summary=row[0]
        messages=db.execute('SELECT id,role,body FROM messages WHERE sid=? AND id>? AND id<=? ORDER BY id',
                            (sid,max(prev,gap),end)).fetchall()
        return payload(prev,summary,messages,gap)
