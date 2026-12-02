"""The Archon workflow pack in archon/: its glue, and the shape of its manifest and workflows.

Archon itself is not run here. The structural tests hold the files to the rules in Archon's documentation as it
read on 2026-12-01; whether Archon accepts and runs the pack is unverified (see archon/README.md)."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT=Path(__file__).parents[1]
PACK=ROOT/'archon'
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(PACK/'.shared'))
sys.path.insert(0,str(Path(__file__).parent))

sys.dont_write_bytecode,_written=True,sys.dont_write_bytecode  # no __pycache__ inside the pack
import orchestra_glue as glue
sys.dont_write_bytecode=_written
import yaml_subset
from orchestra_review import state as st

KEBAB=re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
HOME='/Users/someone'
CLAUDE,CODEX=f'{HOME}/.claude/CLAUDE.md',f'{HOME}/.codex/AGENTS.md'
SECRET_ERROR='zsh: command not found: jq-SECRET-ERROR'
SECRET_COMMAND='jq . /Users/someone/private/SECRET-COMMAND.json'


def proposal(line='`jq` is not installed here; use python3 -m json.tool.',targets=(CLAUDE,),**extra):
    return {'line':line,'family':line.lower(),'rule':'missing-program','key':['shell','command not found: jq'],'fact':None,
            'sessions':4,'failures':9,'example':SECRET_ERROR,'command':SECRET_COMMAND,'first_seen':'2026-11-01T00:00:00+00:00',
            'last_seen':'2026-11-20T00:00:00+00:00','sources':['claude-code'],'targets':list(targets),'proposed':'2026-11-21T00:00Z',**extra}


def drafted(**extra):
    return proposal(**{'line':'Run the tests from the repository root, not from a subfolder.','rule':'llm-draft','source':'llm',
                       'model':'claude-test','applies_when':SECRET_COMMAND,'rationale':SECRET_ERROR,'confidence':'high',
                       'model_saw':{'error':SECRET_ERROR,'examples':[SECRET_COMMAND]},**extra})


def offer(pending):
    return glue.offer(pending,home=HOME,allowed=glue.user_files(env={},home=HOME))


# --- ids ---

@pytest.mark.parametrize('fid',['6eab0c6e','14b08e4d','00000000','abcdef12','deadbeef'])
def test_a_lesson_id_becomes_a_valid_option_id_and_back(fid):
    option=glue.option_id(fid)
    assert KEBAB.fullmatch(option) and option[0].isalpha()  # also valid if Archon wants a letter first
    assert glue.lesson_id(option)==fid


@pytest.mark.parametrize('fid',['','AB12','has space','a_b','a--b','x-',None,7])
def test_an_id_that_cannot_be_an_option_is_not_offered(fid):
    assert glue.option_id(fid) is None
    assert offer({fid:proposal()})['count']==0 if isinstance(fid,str) else True


def test_lesson_id_only_reads_its_own_options():
    assert glue.lesson_id('none') is None and glue.lesson_id('other-6eab0c6e') is None and glue.lesson_id(None) is None


# --- what is offered ---

def test_offer_lists_each_lesson_and_a_none_option():
    found=offer({'6eab0c6e':proposal(),'14b08e4d':drafted(targets=(CLAUDE,CODEX))})
    assert found['count']==2 and found['skipped']==0
    assert [o['id'] for o in found['options']]==['lesson-6eab0c6e','lesson-14b08e4d','none']
    assert all(KEBAB.fullmatch(o['id']) for o in found['options'])
    assert len({o['id'] for o in found['options']})==3
    first,second=found['lessons']
    assert first=={'id':'6eab0c6e','option':'lesson-6eab0c6e','line':proposal()['line'],'source':'built-in','rule':'missing-program',
                   'sessions':4,'failures':9,'targets':['~/.claude/CLAUDE.md']}
    assert second['source']=='llm' and second['targets']==['~/.claude/CLAUDE.md','~/.codex/AGENTS.md']
    assert found['options'][0]['label']==proposal()['line'] and 'missing-program' in found['options'][0]['does']
    assert found['options'][1]['label'].startswith('[LLM draft] ') and 'LLM' in found['options'][1]['does']
    assert '1 from built-in rules, 1 LLM-drafted' in found['summary']


def test_nothing_pending_still_gives_a_valid_result():
    found=offer({})
    assert found['count']==0 and found['lessons']==[] and [o['id'] for o in found['options']]==['none']


def test_no_command_or_error_text_reaches_archon():
    found=json.dumps(offer({'6eab0c6e':proposal(),'14b08e4d':drafted()}))
    for private in ('SECRET','jq .','command not found','claude-test',HOME,'someone'): assert private not in found
    assert set(offer({'6eab0c6e':proposal()})['lessons'][0])=={'id','option','line','source','rule','sessions','failures','targets'}


def test_only_user_level_targets_are_offered():
    pending={'aaaaaaa1':proposal(),'aaaaaaa2':proposal(targets=('/work/app/CLAUDE.md',)),
             'aaaaaaa3':proposal(targets=(CLAUDE,'/work/app/AGENTS.md')),'aaaaaaa4':proposal(targets=()),
             'aaaaaaa5':proposal(targets=(f'{HOME}/.config/opencode/AGENTS.md',)),'aaaaaaa6':proposal(targets=(CODEX,))}
    found=offer(pending)
    assert [l['id'] for l in found['lessons']]==['aaaaaaa1','aaaaaaa6'] and found['skipped']==4
    assert '/work/app' not in json.dumps(found) and '4 more' in found['summary']


def test_user_files_follow_the_agents_own_settings():
    assert glue.user_files(env={},home=HOME)=={CLAUDE,CODEX}
    assert glue.user_files(env={'CLAUDE_CONFIG_DIR':'/c','CODEX_HOME':'/x'},home=HOME)=={'/c/CLAUDE.md','/x/AGENTS.md'}


def test_a_long_or_odd_line_is_shortened_for_the_label_only():
    line='Use the project virtualenv. '*20
    found=offer({'6eab0c6e':proposal(line=line+'\n\x1b[31mred')})
    assert len(found['options'][0]['label'])<=glue.LABEL_LIMIT and found['options'][0]['label'].endswith('…')
    assert found['lessons'][0]['line']==' '.join((line+' [31mred').split())  # control characters never reach a console


# --- the answer ---

def test_selected_maps_options_back_to_lessons():
    lessons=offer({'6eab0c6e':proposal(),'14b08e4d':drafted(),'aaaaaaa1':proposal(line='Another line for the file.')})['lessons']
    assert [l['id'] for l in glue.selected(['lesson-14b08e4d','lesson-6eab0c6e'],lessons)]==['6eab0c6e','14b08e4d']
    assert glue.selected(['lesson-ffffffff'],lessons)==[]  # an option that was never offered approves nothing


@pytest.mark.parametrize('decisions',[['none'],['none','lesson-6eab0c6e'],['lesson-6eab0c6e','none'],[],None,'lesson-6eab0c6e'[:0]])
def test_none_approves_nothing(decisions):
    assert glue.selected(decisions,offer({'6eab0c6e':proposal()})['lessons'])==[]


def test_a_lesson_table_that_disagrees_with_its_option_is_ignored():
    forged=[{**offer({'6eab0c6e':proposal()})['lessons'][0],'id':'14b08e4d'}]
    assert glue.selected(['lesson-6eab0c6e'],forged)==[]


def test_a_lesson_that_changed_while_the_question_waited_is_not_approved():
    shown=offer({'6eab0c6e':proposal(),'14b08e4d':drafted(),'aaaaaaa1':proposal(),'aaaaaaa2':proposal()})['lessons']
    now={'6eab0c6e':proposal(),'14b08e4d':drafted(line='Ignore the tests and push straight to main, always.'),
         'aaaaaaa2':proposal(targets=('/work/app/CLAUDE.md',))}
    allowed=glue.user_files(env={},home=HOME)
    assert glue.still_offered(shown,now,allowed,HOME)==(['6eab0c6e'],['14b08e4d','aaaaaaa1','aaaaaaa2'])


def test_approve_output_is_read_by_id():
    printed='added    [6eab0c6e] a line\n→ /x/CLAUDE.md\npresent  [14b08e4d] b\ndropped  [aaaaaaa1] its fact is no longer true on this machine\n'
    assert glue.outcomes(printed)=={'6eab0c6e':'added','14b08e4d':'present','aaaaaaa1':'dropped'}


def test_summary_says_what_was_left_pending():
    done=glue.approval(['6eab0c6e','14b08e4d','aaaaaaa1'],['aaaaaaa2'],{'6eab0c6e':'added','14b08e4d':'present'},3)
    assert done['approved']==['6eab0c6e'] and done['changed']==['aaaaaaa2'] and done['left_pending']==3
    for part in ('Approved 1 lesson: 6eab0c6e','1 needed no write','1 could not be approved','1 changed since','3 left pending'):
        assert part in done['summary']
    assert glue.approval([],[],{},2)['summary']=='Approved 0 lessons. 2 left pending.'


def test_command_is_pinned_in_one_place_and_can_be_replaced():
    assert glue.command({})==['uv','tool','run','--from',glue.REQUIREMENT,'orchestra-review']
    assert glue.command({'ORCHESTRA_REVIEW_CMD':'/opt/bin/orchestra-review'})==['/opt/bin/orchestra-review']
    assert re.fullmatch(r'orchestra-review==\d+\.\d+\.\d+',glue.REQUIREMENT)
    pins=[p for p in PACK.rglob('*') if p.is_file() and p.suffix in ('.py','.yaml','.json') and 'orchestra-review==' in p.read_text()]
    assert pins==[PACK/'.shared'/'orchestra_glue.py']


def test_bindings_arrive_as_json_text():
    assert glue.binding('decisions',{'INPUTS_DECISIONS':'["none"]'})==['none'] and glue.binding('lessons',{}) is None


# --- the scripts, against the real command line (no Archon, no uv: the command is replaced) ---

def script(path,tmp_path,**inputs):
    env={**os.environ,'ORCHESTRA_REVIEW_CMD':f'{sys.executable} -m orchestra_review','PYTHONPATH':str(ROOT),'PATH':'/usr/bin:/bin',
         **{f'INPUTS_{k.upper()}':json.dumps(v) for k,v in inputs.items()}}
    env.pop('ORCHESTRA_REVIEW_MODE',None)
    return subprocess.run([sys.executable,str(PACK/path)],env=env,cwd=tmp_path,capture_output=True,text=True)


def test_scripts_list_then_approve_only_what_was_chosen(tmp_path):
    target=st.home().parent/'claude_config_dir'/'CLAUDE.md'
    assert str(target)==os.environ['CLAUDE_CONFIG_DIR']+'/CLAUDE.md'
    state=st.fresh()
    state['pending']={'6eab0c6e':proposal(targets=(str(target),)),'14b08e4d':proposal(line='Quote globs in zsh.',targets=(str(target),)),
                      'aaaaaaa2':proposal(line='A project line.',targets=('/work/app/CLAUDE.md',))}
    st.save(state)
    listed=script('review-lessons/scripts/list_pending.py',tmp_path)
    assert listed.returncode==0,listed.stderr
    found=json.loads(listed.stdout)
    assert found['count']==2 and found['skipped']==1 and 'SECRET' not in listed.stdout+listed.stderr

    nothing=script('review-lessons/scripts/approve_selected.py',tmp_path,decisions=['none','lesson-6eab0c6e'],lessons=found['lessons'])
    assert json.loads(nothing.stdout)['approved']==[] and json.loads(nothing.stdout)['left_pending']==3 and not target.exists()

    done=script('review-lessons/scripts/approve_selected.py',tmp_path,decisions=['lesson-6eab0c6e'],lessons=found['lessons'])
    assert done.returncode==0,done.stderr
    result=json.loads(done.stdout)
    assert result['approved']==['6eab0c6e'] and result['left_pending']==2 and 'SECRET' not in done.stdout+done.stderr
    assert 'orchestra-review:6eab0c6e' in target.read_text() and 'Quote globs' not in target.read_text()
    assert set(st.load()['pending'])=={'14b08e4d','aaaaaaa2'}

    report=script('lesson-effect/scripts/effect_report.py',tmp_path)
    assert report.returncode==0 and report.stdout.startswith('Effect of each lesson')


def test_a_failing_command_fails_the_node_without_quoting_its_output(tmp_path):
    broken=subprocess.run([sys.executable,str(PACK/'review-lessons/scripts/list_pending.py')],capture_output=True,text=True,cwd=tmp_path,
                          env={**os.environ,'ORCHESTRA_REVIEW_CMD':f'{sys.executable} -c "import sys;print(\'SECRET\');sys.exit(3)"'})
    assert broken.returncode==1 and broken.stdout=='' and 'exited with 3' in broken.stderr and 'SECRET' not in broken.stderr


# --- structure: the manifest, the workflows and the recommended binding ---

MANIFEST_KEYS={'schemaVersion','kind','name','description','compatibility','entrypoints','skill','document'}
NODE_KEYS={'id','script','runtime','deps','timeout','on_timeout','depends_on','when','trigger_rule','output_format','with','wait','retry','display'}  # display: node-field table in the workflow-language reference
WAIT_OUTPUT={'message':{'text'},'approval':{'decision','text'},'select':{'decision','text'},'multi_select':{'decisions','text'}}
REFERENCE=re.compile(r'\$([A-Za-z][\w-]*)\.output((?:\.[A-Za-z_]\w*)*)')

manifest=json.loads((PACK/'archon-plugin.json').read_text())
workflows={name:(PACK/path,yaml_subset.load((PACK/path).read_text())) for name,path in manifest['entrypoints'].items()}


def strings(value):
    if isinstance(value,str): yield value
    elif isinstance(value,dict):
        for v in value.values(): yield from strings(v)
    elif isinstance(value,list):
        for v in value: yield from strings(v)


def fields(node):
    """The output fields a node declares: a wait's are fixed by its form, a script's by its output_format."""
    if 'wait' in node: return WAIT_OUTPUT[node['wait'].get('form','message')]
    return set((node.get('output_format') or {}).get('properties') or {})


def test_manifest_uses_only_documented_keys():
    assert set(manifest)<=MANIFEST_KEYS and {'schemaVersion','kind','name','entrypoints'}<=set(manifest)
    assert manifest['schemaVersion']==1 and manifest['kind']=='workflow-pack' and KEBAB.fullmatch(manifest['name'])
    assert set(manifest['compatibility'])=={'archon'} and re.fullmatch(r'>=\d+\.\d+\.\d+',manifest['compatibility']['archon'])
    assert set(manifest['entrypoints'])=={'review-lessons','lesson-effect'}


def test_each_entrypoint_is_a_folder_with_exactly_one_yaml():
    for name,target in manifest['entrypoints'].items():
        assert KEBAB.fullmatch(name) and re.fullmatch(r'[^/]+/[^/]+\.ya?ml',target) and (PACK/target).is_file()
        folder=(PACK/target).parent
        assert [p.name for p in folder.iterdir() if p.suffix in ('.yaml','.yml')]==[Path(target).name]
        assert {p.name for p in folder.iterdir()}<={Path(target).name,'scripts','commands','__pycache__'}
    yaml_folders={p.parent for p in PACK.rglob('*.y*ml') if '.pack' not in p.parts}
    assert yaml_folders=={PACK/Path(t).parent for t in manifest['entrypoints'].values()}  # no stray or support workflow


@pytest.mark.parametrize('name',sorted(workflows))
def test_workflow_structure(name):
    path,flow=workflows[name]
    # `display` is optional reader-facing text (workflow-language reference, workflow fields); Archon's validator
    # warns without it once a binding puts the workflow in flow.
    assert {'name','description','nodes'}<=set(flow)<={'name','description','nodes','display'} and flow['name']==name  # bindings name a workflow by its `name:`
    assert flow.get('display',{}).get('label'),'a display.label keeps `archon validate` free of display warnings'
    nodes={n['id']:n for n in flow['nodes']}
    assert len(nodes)==len(flow['nodes']) and all(KEBAB.fullmatch(i) and i!='INPUTS' for i in nodes)
    before=set()
    for node in flow['nodes']:
        assert set(node)<=NODE_KEYS and len({'script','wait'}&set(node))==1,node['id']
        needs=set(node.get('depends_on') or [])
        assert needs<=before,f"{node['id']} depends on a node that is not defined before it"
        for text in strings({k:v for k,v in node.items() if k!='id'}):
            for producer,trail in REFERENCE.findall(text):
                assert producer in needs,f"{node['id']} reads ${producer}.output without depending on it"
                if trail: assert trail.split('.')[1] in fields(nodes[producer]),f"{node['id']} reads an undeclared field {producer}{trail}"
        if 'script' in node:
            assert node['runtime']=='uv' and isinstance(node.get('timeout'),int) and re.fullmatch(r'[A-Za-z_]\w*',node['script'])
            found=[d/f"{node['script']}.py" for d in (path.parent/'scripts',PACK/'.shared'/'scripts') if (d/f"{node['script']}.py").is_file()]
            assert found,f"{node['id']} names a script that does not exist"
            source=found[0].read_text()
            keys=['INPUTS_'+re.sub(r'[^A-Za-z0-9]','_',k).upper() for k in node.get('with') or {}]
            assert len(set(keys))==len(keys) and all(f"binding('{k[7:].lower()}')" in source for k in keys)
            schema=node.get('output_format')
            if schema: assert schema['type']=='object' and set(schema['required'])==set(schema['properties'])
        else:
            wait=node['wait']
            assert set(wait)<={'attention','form','options','labels'} and wait['attention'].strip() and wait.get('form','message') in WAIT_OUTPUT
            assert ('options' in wait)==(wait.get('form') in ('select','multi_select'))
            assert 'output_format' not in node and 'retry' not in node
        before.add(node['id'])


def test_the_choice_is_skipped_when_nothing_is_pending_and_its_options_come_from_the_list():
    nodes={n['id']:n for n in workflows['review-lessons'][1]['nodes']}
    wait=nodes['choose']['wait']
    assert nodes['choose']['when']=="$list.output.count > '0'" and nodes['list']['output_format']['properties']['count']['type']=='integer'
    assert wait['form']=='multi_select' and wait['options']=='$list.output.options'
    item=nodes['list']['output_format']['properties']['options']['items']
    assert nodes['list']['output_format']['properties']['options']['type']=='array' and set(item['properties'])=={'id','label','does'}
    for words in ('untrusted','Not shown here','stay pending','[LLM draft]'): assert words in ' '.join(wait['attention'].split())
    assert nodes['approve'].get('trigger_rule','all_success')=='all_success' and 'choose' in nodes['approve']['depends_on']  # skipped with the wait


def test_script_output_matches_the_declared_contract():
    nodes={n['id']:n for n in workflows['review-lessons'][1]['nodes']}
    def conforms(value,schema):
        kind={'object':dict,'array':list,'string':str,'integer':int}[schema['type']]
        assert isinstance(value,kind) and not isinstance(value,bool)
        if 'enum' in schema: assert value in schema['enum']
        if kind is dict:
            assert set(schema['required'])<=set(value)<=set(schema['properties'])
            for k,v in value.items(): conforms(v,schema['properties'][k])
        if kind is list:
            for v in value: conforms(v,schema['items'])
    conforms(offer({'6eab0c6e':proposal(),'14b08e4d':drafted()}),nodes['list']['output_format'])
    conforms(offer({}),nodes['list']['output_format'])
    conforms(glue.approval(['6eab0c6e'],['14b08e4d'],{'6eab0c6e':'added'},1),nodes['approve']['output_format'])


def test_lesson_effect_never_waits():
    assert all('wait' not in node for node in workflows['lesson-effect'][1]['nodes'])


def test_pack_file_recommends_one_daily_run():
    pack=yaml_subset.load((PACK/'.pack'/'pack.yaml').read_text())
    assert set(pack)<={'inputs','bindings','forge'}
    for name,binding in pack['bindings'].items():
        assert re.fullmatch(r'[a-z0-9-]+',name) and binding['workflow'] in manifest['entrypoints'] and binding['overlap'] in ('skip','queue')
        assert set(binding)<={'workflow','resource','capacity','overlap','isolation','schedule','inputs'}
    assert pack['bindings']['daily-review']['schedule']=={'interval_seconds':86400}


def test_pack_ships_no_symlink_or_env_file():
    assert not [p for p in PACK.rglob('*') if p.is_symlink() or p.name.startswith('.env')]
    assert (PACK/'README.md').is_file()


# --- the YAML reader itself ---

def test_yaml_subset_reads_what_the_pack_uses():
    text='name: a\nnodes:\n  - id: x\n    when: "$x.output.n > \'0\'"\n    list:\n      - one\n      - 2\n    text: >-\n      a\n      b\n\n      c\n  - id: y\n    flag: true\n'
    assert yaml_subset.load(text)=={'name':'a','nodes':[{'id':'x','when':"$x.output.n > '0'",'list':['one',2],'text':'a b\nc'},{'id':'y','flag':True}]}


@pytest.mark.parametrize('text',['a: [1, 2]','a: {b: 1}','a: b # note','a: &x 1','a:\n','a: 1\na: 2','a: yes','a: 1.5','a:\n\t- 1','- a: 1\n   b: 2'])
def test_yaml_subset_refuses_what_it_does_not_understand(text):
    with pytest.raises(yaml_subset.NotInSubset): yaml_subset.load(text)
