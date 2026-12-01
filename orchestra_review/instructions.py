"""Applied fixes live in instruction files with a dated marker, so later runs can measure whether they worked."""
from datetime import datetime,timezone
import os
from pathlib import Path
import re

# The time matters: sessions that started earlier the same day ran without the line.
MARKER=re.compile(r'<!-- orchestra-review:([0-9a-f]{8}) (\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?) -->')
HEADING='## Known environment mistakes'
MIN_AFTER=5  # below this many sessions after a fix, the comparison is reported as too early


def global_files():
    """The instruction file each agent reads in every project, keyed by the session source it governs."""
    claude=Path(os.environ['CLAUDE_CONFIG_DIR']) if os.environ.get('CLAUDE_CONFIG_DIR') else Path.home()/'.claude'
    opencode=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'opencode'
    codex=Path(os.environ['CODEX_HOME']) if os.environ.get('CODEX_HOME') else Path.home()/'.codex'
    return {'claude-code':claude/'CLAUDE.md','opencode':opencode/'AGENTS.md','codex':codex/'AGENTS.md'}


def markers(path):
    path=Path(path)
    if not path.is_file(): return []
    return [(m[1],stamp(m[2])) for m in MARKER.finditer(path.read_text(encoding='utf-8',errors='replace'))]


def norm(line):
    """What makes two lines the same lesson: their text, ignoring case and spacing. Ids come from the error text,
    so one lesson can arrive under two ids (an error that embeds a path); its line is the same either way."""
    return ' '.join(line.split()).lower() if isinstance(line,str) and line.strip() else None


def marked(path):
    """(id, line text, time) for every line carrying a marker."""
    path=Path(path)
    if not path.is_file(): return []
    found=[]
    for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
        m=MARKER.search(line)
        if m: found.append((m[1],re.sub(r'^\s*[-*]\s+','',line[:m.start()]).strip(),stamp(m[2])))
    return found


def stamp(text):
    return datetime.fromisoformat(text.replace('Z','+00:00')).replace(tzinfo=timezone.utc)


def apply(path,fixes,now=None):
    """Append each fix once; fixes already marked in the file are skipped. Returns the ids written."""
    path=Path(path)
    present={fid for fid,_ in markers(path)}
    texts={norm(text) for _,text,_ in marked(path)}  # the same line under another id is already there
    new=[]
    for f in fixes:
        if f.line and f.id not in present and norm(f.line) not in texts: new.append(f);texts.add(norm(f.line))
    if not new: return []
    now=(now or datetime.now(timezone.utc)).strftime('%Y-%m-%dT%H:%MZ')
    text=path.read_text(encoding='utf-8') if path.is_file() else ''
    lines=''.join(f'- {f.line} <!-- orchestra-review:{f.id} {now} -->\n' for f in new)
    if text and not text.endswith('\n'): text+='\n'
    if 'orchestra-review:' not in text and HEADING not in text: text+=('\n' if text else '')+HEADING+'\n\n'
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text+lines,encoding='utf-8')
    return [f.id for f in new]


def remove(path,fid):
    """Deletes the line carrying this fix's marker. Returns whether a line was removed."""
    path=Path(path)
    if not path.is_file(): return False
    lines=path.read_text(encoding='utf-8').splitlines(keepends=True)
    kept=[line for line in lines if f'<!-- orchestra-review:{fid} ' not in line]
    if len(kept)==len(lines): return False
    path.write_text(''.join(kept),encoding='utf-8')
    return True


def governed(path,sessions):
    """Sessions whose agent reads this file: a global file governs its agent; a project file governs its project."""
    path=Path(path).expanduser().resolve()
    for source,global_path in global_files().items():
        if path==global_path.expanduser().resolve(): return [s for s in sessions if s.source==source]
    root=str(path.parent)
    return [s for s in sessions if s.project and (s.project==root or s.project.startswith(root+os.sep))]


def measure(fid,added,sessions,hits_by_id,exposed=None):
    """How many governed sessions hit the mistake before and after the fix was added.
    With `exposed` (a step predicate), each side also counts the sessions that tried the action, and the verdict
    is judged on those alone: a session that never tried the action cannot show whether the fix worked."""
    hit=hits_by_id.get(fid,set())
    row={'id':fid,'added':added.strftime('%Y-%m-%dT%H:%MZ'),'exposure_known':exposed is not None}
    for side,group in (('before',[s for s in sessions if s.started and s.started<added]),
                       ('after',[s for s in sessions if s.started and s.started>=added])):
        hits=[s for s in group if (s.source,s.id) in hit]
        tried=[s for s in group if (s.source,s.id) in hit or any(exposed(x) for x in s.steps)] if exposed else None
        row[side]={'sessions':len(group),'tried':len(tried) if tried is not None else None,'hit':len(hits)}
    basis='tried' if exposed else 'sessions'
    after=row['after'][basis]
    row['verdict']=('too early' if after<MIN_AFTER else
                    'stopped' if row['after']['hit']==0 and row['before']['hit'] else
                    'still happening' if row['after']['hit'] else 'not seen before or after')
    return row
