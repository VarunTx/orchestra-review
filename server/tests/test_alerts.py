"""watch.sh and backup.sh tell a monitor that all is well. The monitor sends an email when that stops."""
import http.server
import os
import subprocess
import threading
from pathlib import Path

import pytest

SERVER=Path(__file__).parents[1]


@pytest.fixture
def web():
    """Stands in for both the watched sites and the monitor. `web.seen` holds each report as (path, body)."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith('/report'): seen.append((self.path,self.rfile.read(int(self.headers.get('content-length',0))).decode()))
            if self.path=='/report/flaky' and len(seen)==1: return  # the first try gets no answer at all
            self.send_response({'/broken':503,'/moved':301}.get(self.path,200))
            if self.path=='/moved': self.send_header('location','/fine')
            self.send_header('content-length','9' if self.path=='/cut-short' else '0');self.end_headers()
        do_POST=do_GET
        def log_message(self,*_): pass
    seen=[]
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    server.seen,server.url=seen,f'http://127.0.0.1:{server.server_port}'
    yield server
    server.shutdown();server.server_close()


def watch(*args): return subprocess.run(['sh',SERVER/'watch.sh',*args],capture_output=True,text=True,timeout=30)


def test_working_sites_are_reported(web):
    assert watch(web.url+'/report',web.url+'/one',web.url+'/two').returncode==0
    assert web.seen==[('/report','')]


@pytest.mark.parametrize('path,code',[('/broken','503'),('/moved','301'),('/cut-short','200 (curl error 18)')])
def test_one_bad_site_holds_the_report_back_and_is_named(web,path,code):
    assert watch(web.url+'/report',web.url+path,web.url+'/fine').returncode==1
    [(where,note)]=web.seen
    assert where=='/report/log' and note.strip()==f'{web.url}{path} answered {code}'


def test_a_site_that_cannot_be_reached_holds_the_report_back(web):
    assert watch(web.url+'/report','http://127.0.0.1:1/').returncode==1
    assert [where for where,_ in web.seen]==['/report/log']


def test_a_dropped_report_is_sent_again(web,tmp_path):
    assert watch(web.url+'/report/flaky',web.url+'/fine').returncode==0
    assert web.seen==[('/report/flaky','')]*2
    web.seen.clear()
    assert 'not reported' not in back_up(tmp_path,web.url+'/report/flaky','echo data').stdout
    assert web.seen==[('/report/flaky','')]*2


def test_watching_nothing_is_an_error_not_good_news(web):
    ran=watch(web.url+'/report')
    assert ran.returncode!=0 and 'usage' in ran.stderr and web.seen==[]


def back_up(tmp_path,report,dump):
    """Runs backup.sh with a `docker` that finds the service and then runs `dump` in place of pg_dump."""
    fake=tmp_path/'bin'/'docker';fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\ncase $1 in ps) echo id;; exec) echo postgresql://x;; run) {dump};; esac\n');fake.chmod(0o755)
    env={**os.environ,'PATH':f'{fake.parent}:{os.environ["PATH"]}','BACKUP_FOLDER':str(tmp_path/'copies')}
    env.pop('REPORT_URL',None)
    if report: env['REPORT_URL']=report
    return subprocess.run(['sh',SERVER/'backup.sh'],env=env,capture_output=True,text=True,timeout=30)


def test_a_saved_backup_is_reported(web,tmp_path):
    assert back_up(tmp_path,web.url+'/report','echo data').returncode==0
    assert web.seen==[('/report','')] and len(list((tmp_path/'copies').glob('*.dump')))==1


def test_a_failed_backup_is_not_reported(web,tmp_path):
    assert back_up(tmp_path,web.url+'/report','exit 1').returncode!=0
    assert web.seen==[] and not list((tmp_path/'copies').glob('*.dump'))


def test_a_backup_works_without_a_monitor_or_when_it_is_down(tmp_path):
    assert back_up(tmp_path,None,'echo data').returncode==0
    (tmp_path/'bin'/'docker').unlink();(tmp_path/'bin').rmdir()
    ran=back_up(tmp_path,'http://127.0.0.1:1/','echo data')
    assert ran.returncode==0 and 'saved account-' in ran.stdout and 'not reported' in ran.stdout
