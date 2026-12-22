"""Runs the real service against a real Postgres (TEST_DATABASE_URL) and a stand-in for GitHub, over real HTTP."""
import os
from pathlib import Path
import socket
import sys
import threading
import time

import httpx
import psycopg
import pytest
import uvicorn

sys.path[:0]=[str(Path(__file__).parents[1]),str(Path(__file__).parents[2]),str(Path(__file__).parent)]

import fake_github
from account.app import create_app


def free_port():
    with socket.socket() as s: s.bind(('127.0.0.1',0));return s.getsockname()[1]


def serve(app,port):
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning',access_log=False))
    threading.Thread(target=server.run,daemon=True).start()
    for _ in range(500):
        if server.started: return server
        time.sleep(.01)
    raise RuntimeError('the server did not start')


@pytest.fixture(scope='session')
def running():
    url=os.environ.get('TEST_DATABASE_URL') or pytest.skip('TEST_DATABASE_URL is not set',allow_module_level=True)
    port,github_port=free_port(),free_port();base=f'http://127.0.0.1:{port}'
    with psycopg.connect(url,autocommit=True) as c: c.execute('DROP SCHEMA public CASCADE');c.execute('CREATE SCHEMA public')
    github=fake_github.create(base+'/auth/callback')
    app=create_app(url,fake_github.CLIENT_ID,fake_github.CLIENT_SECRET,base,f'http://127.0.0.1:{github_port}',f'http://127.0.0.1:{github_port}',ip_header='X-Test-Address')
    servers=[serve(github,github_port),serve(app,port)]
    yield type('Running',(),{'base':base,'github':github,'app':app,'database':url})
    for s in servers: s.should_exit=True


@pytest.fixture
def service(running):
    """A clean database for each test, and its own address so that no test uses up another's rate limit."""
    with psycopg.connect(running.database,autocommit=True) as c: c.execute('TRUNCATE users RESTART IDENTITY CASCADE')
    running.github.state.person,running.github.state.refuse={'id':1001,'login':'octo-sam'},None
    return running


@pytest.fixture
def browser(service,request):
    opened=[]
    def new(address=None):
        # Keeping every connection open avoids a rare fault in httpx when many threads share one client and it closes spares.
        client=httpx.Client(base_url=service.base,follow_redirects=True,limits=httpx.Limits(max_keepalive_connections=100),headers={'X-Test-Address':address or f'{request.node.name}-{len(opened)}'})
        opened.append(client);return client
    yield new
    for client in opened: client.close()
