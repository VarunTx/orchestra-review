"""One anonymous ping a week, so the author can count how many people use orchestra-review.

What is sent: a random install id (made here, tied to nothing), the version, the OS family, which agents have logs,
and whether the run came from a command or the Claude Code hook. Never log content, paths, commands, project names,
mistakes or fixes. The site that receives it logs no IP address.

The first run only explains this; pings start from the next run. Off with any of:
  orchestra-review telemetry off · DO_NOT_TRACK=1 · ORCHESTRA_REVIEW_TELEMETRY=0
It is also off in CI."""
from datetime import datetime,timezone
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import uuid

from . import state as st

URL='https://review.varuntx.us/ping'
NOTICE=('orchestra-review sends one anonymous ping a week (a random id, the version, OS and which agents you use) so its '
        'author can count users. It never sends log content, paths, commands or mistakes.\n'
        'Turn it off with `orchestra-review telemetry off` or DO_NOT_TRACK=1. Nothing is sent during this first run.')
OFF_VALUES={'0','off','false','no'}


def path():
    return st.home()/'telemetry.json'


def load():
    try: data=json.loads(path().read_text(encoding='utf-8'))
    except (OSError,ValueError): data={}
    return data if isinstance(data,dict) else {}


def save(data):
    try:
        path().parent.mkdir(parents=True,exist_ok=True)
        path().write_text(json.dumps(data,indent=1)+'\n',encoding='utf-8')
    except OSError: pass


def env_off():
    """Why telemetry is off by environment, or None."""
    dnt=os.environ.get('DO_NOT_TRACK','').strip().lower()
    if dnt and dnt not in OFF_VALUES: return 'DO_NOT_TRACK is set'
    if os.environ.get('ORCHESTRA_REVIEW_TELEMETRY','').strip().lower() in OFF_VALUES: return 'ORCHESTRA_REVIEW_TELEMETRY is off'
    if os.environ.get('CI'): return 'running in CI'
    return None


def enabled():
    return env_off() is None and load().get('enabled',True) is not False


def week(now=None):
    year,number,_=(now or datetime.now(timezone.utc)).isocalendar()
    return f'{year}-W{number:02d}'


def payload(data,agents,via):
    os_name={'darwin':'macos','linux':'linux','win32':'windows'}.get(sys.platform,'other')
    agents='.'.join(sorted(a for a in agents if re.fullmatch(r'[a-z-]{1,20}',a)))[:60]
    from .cli import version
    return {'e':'cli','id':data['id'],'v':re.sub(r'[^0-9A-Za-z.+-]','',version())[:20],'os':os_name,'a':agents or 'none',
            'via':via if via in ('cmd','hook') else 'cmd'}


def maybe_ping(agents=(),via='cmd',opener=urllib.request.urlopen,now=None,stderr=None):
    """Sends at most one ping per ISO week. Returns what was sent, or None. Never raises and never waits long."""
    try:
        if env_off(): return None
        data=load()
        if data.get('enabled',True) is False: return None
        if not data.get('notice'):
            if via!='cmd': return None  # the hook cannot show the notice, so nothing is sent until a command has
            print(NOTICE,file=stderr or sys.stderr)
            data.update(notice=st.now(),id=data.get('id') or uuid.uuid4().hex,enabled=True);save(data)
            return None
        data.setdefault('id',uuid.uuid4().hex)
        this_week=week(now)
        if data.get('sent')==this_week: return None
        sent=payload(data,agents,via)
        opener(urllib.request.Request(URL+'?'+urllib.parse.urlencode(sent),method='POST',
                                      headers={'User-Agent':'orchestra-review'}),timeout=2).close()
        data['sent']=this_week;save(data)
        return sent
    except Exception:
        return None


def set_enabled(on):
    data=load();data['enabled']=bool(on);data.setdefault('notice',st.now())
    if on: data.setdefault('id',uuid.uuid4().hex)
    save(data)


def status():
    data=load();why=env_off()
    if why: return f'off ({why})'
    if data.get('enabled',True) is False: return 'off (orchestra-review telemetry off)'
    if not data.get('notice'): return 'on; nothing sent yet (the first run only shows a notice)'
    return f"on; last ping in {data['sent']}" if data.get('sent') else 'on; no ping sent yet'
