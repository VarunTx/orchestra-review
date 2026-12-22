"""Everything the account service stores, and the only place that talks to Postgres.

Every query about a person's data takes their user id, so one account can never name another's rows."""
import hashlib
from pathlib import Path
import secrets

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

MIGRATIONS=Path(__file__).parents[1]/'migrations'
DAYS={'web':30,'cli':365}  # how long a sign-in lasts
MAX_LESSONS=500


class TooMany(Exception): pass
class Gone(Exception): pass


def digest(token):
    """Tokens are 256 random bits, so a plain hash is enough: there is nothing to guess."""
    return hashlib.sha256(token.encode()).digest()


class Database:
    def __init__(self,url):
        # No connection is held while idle, so a database that sleeps when unused can; each is checked before use,
        # because a database that slept has dropped it. After an outage, a short reconnect_timeout lets the next request
        # try again at once; by default the pool waits longer and longer between attempts.
        self.pool=ConnectionPool(url,min_size=0,max_size=8,timeout=5,reconnect_timeout=5,open=False,check=ConnectionPool.check_connection,kwargs={'row_factory':dict_row})

    def open(self):
        self.pool.open()
        self.migrate()

    def close(self): self.pool.close()

    def migrate(self):
        """Applies each file in migrations/ once, in name order. The lock keeps two starting copies apart."""
        with self.pool.connection(timeout=30) as c:  # a sleeping database can take a while to wake
            c.execute('SELECT pg_advisory_xact_lock(7316204)')
            c.execute('CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())')
            done={r['name'] for r in c.execute('SELECT name FROM schema_migrations')}
            for path in sorted(MIGRATIONS.glob('*.sql')):
                if path.name in done: continue
                c.execute(path.read_text(encoding='utf-8'))
                c.execute('INSERT INTO schema_migrations (name) VALUES (%s)',(path.name,))

    def ready(self):
        with self.pool.connection(timeout=3) as c: c.execute('SELECT 1')

    def sign_in(self,github_id,login,kind,name):
        """Creates the account on first sign-in, and returns a new token. The token itself is never stored."""
        token=secrets.token_urlsafe(32)
        with self.pool.connection() as c:
            c.execute('DELETE FROM sessions WHERE expires_at<now()')
            user=c.execute('INSERT INTO users (github_id,login) VALUES (%s,%s) ON CONFLICT (github_id) '
                           'DO UPDATE SET login=excluded.login RETURNING id',(github_id,login)).fetchone()['id']
            c.execute('INSERT INTO sessions (user_id,token_hash,kind,name,expires_at) VALUES (%s,%s,%s,%s,now()+make_interval(days=>%s))',
                      (user,digest(token),kind,name,DAYS[kind]))
        return token

    def user(self,token,kind):
        """Who a token belongs to, or None. `kind` must match: a command-line token cannot open the account page, and a
        browser's cookie cannot call the API."""
        if not token: return None
        with self.pool.connection() as c:
            return c.execute('UPDATE sessions s SET last_used_at=now() FROM users u WHERE u.id=s.user_id AND s.token_hash=%s AND s.kind=%s '
                             'AND s.expires_at>now() RETURNING u.id,u.login,u.github_id,u.created_at,s.id AS session',(digest(token),kind)).fetchone()

    def sessions(self,user):
        with self.pool.connection() as c:
            return c.execute('SELECT id,kind,name,created_at,last_used_at,expires_at FROM sessions WHERE user_id=%s AND expires_at>now() '
                             'ORDER BY last_used_at DESC',(user,)).fetchall()

    def end_session(self,user,session):
        with self.pool.connection() as c:
            return c.execute('DELETE FROM sessions WHERE user_id=%s AND id=%s',(user,session)).rowcount

    def lessons(self,user):
        with self.pool.connection() as c:
            return c.execute('SELECT id,line,rule,fact,added FROM lessons WHERE user_id=%s ORDER BY added,id',(user,)).fetchall()

    def save_lessons(self,user,lessons):
        with self.pool.connection() as c:  # the row lock makes two uploads take turns, so the limit holds
            if not c.execute('SELECT 1 FROM users WHERE id=%s FOR UPDATE',(user,)).fetchone(): raise Gone  # deleted since the token was checked
            for l in lessons:
                c.execute('INSERT INTO lessons (user_id,id,line,rule,fact,added) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (user_id,id) '
                          'DO UPDATE SET line=excluded.line,rule=excluded.rule,fact=excluded.fact',
                          (user,l['id'],l['line'],l['rule'],Jsonb(l['fact']) if l['fact'] else None,l['added']))
            if c.execute('SELECT count(*) AS n FROM lessons WHERE user_id=%s',(user,)).fetchone()['n']>MAX_LESSONS: raise TooMany

    def delete_lesson(self,user,lesson):
        with self.pool.connection() as c:
            return c.execute('DELETE FROM lessons WHERE user_id=%s AND id=%s',(user,lesson)).rowcount

    def delete_user(self,user):
        """Sessions and lessons go with it (ON DELETE CASCADE)."""
        with self.pool.connection() as c: c.execute('DELETE FROM users WHERE id=%s',(user,))
