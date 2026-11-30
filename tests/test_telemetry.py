"""The weekly usage ping: explained before anything is sent, at most once a week, easy to turn off, no log content."""
from datetime import datetime,timezone
import io
from pathlib import Path
import sys
import urllib.parse

import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))

from orchestra_review import telemetry


class Opener:
    def __init__(self): self.urls=[]
    def __call__(self,request,timeout=None):
        assert timeout and timeout<=2
        self.urls.append(request.full_url)
        return io.BytesIO(b'')


@pytest.fixture(autouse=True)
def tracking_allowed(monkeypatch):
    for name in ('DO_NOT_TRACK','ORCHESTRA_REVIEW_TELEMETRY','CI'): monkeypatch.delenv(name,raising=False)


MONDAY=datetime(2026,11,30,tzinfo=timezone.utc)


def test_first_run_only_explains_then_pings_once_a_week():
    opener,err=Opener(),io.StringIO()
    assert telemetry.maybe_ping({'claude-code'},opener=opener,now=MONDAY,stderr=err) is None
    assert 'anonymous ping' in err.getvalue() and opener.urls==[]
    sent=telemetry.maybe_ping({'claude-code','codex'},opener=opener,now=MONDAY)
    assert sent and len(opener.urls)==1
    assert telemetry.maybe_ping({'claude-code'},opener=opener,now=datetime(2026,12,6,tzinfo=timezone.utc)) is None  # same week
    assert telemetry.maybe_ping({'claude-code'},opener=opener,now=datetime(2026,12,7,tzinfo=timezone.utc))  # next week
    assert len(opener.urls)==2


def test_the_ping_carries_no_log_content():
    opener=Opener()
    telemetry.maybe_ping(opener=opener,now=MONDAY,stderr=io.StringIO())
    telemetry.maybe_ping({'claude-code','codex','/Users/me/secret'},opener=opener,now=MONDAY)
    query=dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(opener.urls[0]).query))
    assert set(query)=={'e','id','v','os','a','via'}
    assert query['a']=='claude-code.codex' and len(query['id'])==32 and 'secret' not in opener.urls[0]


@pytest.mark.parametrize('name,value',[('DO_NOT_TRACK','1'),('ORCHESTRA_REVIEW_TELEMETRY','off'),('CI','true')])
def test_environment_turns_it_off(monkeypatch,name,value):
    opener=Opener()
    telemetry.maybe_ping(opener=opener,now=MONDAY,stderr=io.StringIO())
    monkeypatch.setenv(name,value)
    assert telemetry.maybe_ping(opener=opener,now=MONDAY) is None and opener.urls==[]
    assert telemetry.status().startswith('off')


def test_the_command_turns_it_off_and_the_hook_never_shows_or_sends_first():
    opener=Opener()
    assert telemetry.maybe_ping(via='hook',opener=opener,now=MONDAY) is None and not telemetry.load().get('notice')
    telemetry.set_enabled(False)
    assert telemetry.maybe_ping(opener=opener,now=MONDAY,stderr=io.StringIO()) is None
    assert telemetry.maybe_ping(opener=opener,now=MONDAY) is None and opener.urls==[]
    assert telemetry.status()=='off (orchestra-review telemetry off)'


def test_a_failing_network_is_silent():
    def broken(request,timeout=None): raise OSError('offline')
    telemetry.maybe_ping(opener=broken,now=MONDAY,stderr=io.StringIO())
    assert telemetry.maybe_ping(opener=broken,now=MONDAY) is None
    assert telemetry.load().get('sent') is None  # retried on a later run
