"""Whether a lesson works, from the randomized holdout (holdout.py): the mistake rate in sessions that were shown
the lesson against sessions that had it withheld.

Two comparisons are given for each lesson, because each has a weakness:
- among sessions that tried the action. This is the comparison a reader wants, but trying is decided after the
  session saw (or did not see) the lesson. A line that says "jq is not installed" stops some sessions calling jq at
  all, and those leave the count, so this comparison is no longer purely random;
- among all assigned sessions. This one is purely random, but most sessions never go near the action, so the rates
  are small and the difference is diluted.

The interval for the difference is Newcombe's (1998) hybrid score interval, built from two Wilson intervals. The
p-value is Fisher's exact test, two-sided. Both are computed here with the standard library. Nothing is corrected
for looking at several lessons at once, and it is one person's sessions on one machine."""
from math import comb,sqrt

from . import state as st
from .detectors import by_signature,group
from .fixes import exposure,family,fix_id
from .instructions import norm

MIN_ARM=10  # below this many sessions in either arm, no verdict is given
Z=1.959964  # 95%


def wilson(k,n):
    if not n: return 0.0,1.0
    p=k/n;centre=p+Z*Z/(2*n);spread=Z*sqrt(p*(1-p)/n+Z*Z/(4*n*n));scale=1+Z*Z/n
    return max(0.0,(centre-spread)/scale),min(1.0,(centre+spread)/scale)


def newcombe(k1,n1,k2,n2):
    """95% interval for p1 - p2 (Newcombe 1998, method 10)."""
    p1,p2=k1/n1,k2/n2
    (l1,u1),(l2,u2)=wilson(k1,n1),wilson(k2,n2)
    return p1-p2-sqrt((p1-l1)**2+(u2-p2)**2),p1-p2+sqrt((u1-p1)**2+(p2-l2)**2)


def fisher(k1,n1,k2,n2):
    """Two-sided Fisher exact p-value: the total probability of every table, with the same margins, that is no
    more likely than the one observed."""
    hits=k1+k2;total=comb(n1+n2,hits)
    chance=lambda k:comb(n1,k)*comb(n2,hits-k)/total
    observed=chance(k1)
    return min(1.0,sum(p for p in map(chance,range(max(0,hits-n2),min(n1,hits)+1)) if p<=observed*(1+1e-9)))


def compare(shown,withheld,minimum=MIN_ARM):
    """`shown` and `withheld` are (sessions that hit the mistake, sessions counted)."""
    (k1,n1),(k2,n2)=shown,withheld
    row={'shown':{'hit':k1,'sessions':n1},'withheld':{'hit':k2,'sessions':n2},'difference':None,'interval':None,'p_value':None}
    if min(n1,n2)<minimum:
        row['verdict']=f'too few sessions (needs {minimum} in each group)'
        return row
    low,high=newcombe(k1,n1,k2,n2)
    row.update(difference=k1/n1-k2/n2,interval=[low,high],p_value=fisher(k1,n1,k2,n2))
    row['verdict']=('fewer mistakes when shown' if high<0 else 'more mistakes when shown' if low>0 else
                    'no clear difference: the interval includes zero')
    return row


def measure(sessions,state=None,minimum=MIN_ARM):
    """One row per lesson that has assignments. Only Claude Code's main sessions count: the hook's session id is the
    main session's, and whether a subagent receives the added context is not documented."""
    state=state if state is not None else st.load()
    arms={}
    for a in st.assignments():  # the first assignment a session got is the one it keeps
        if a.get('arm') not in ('shown','withheld'): continue
        for name in {a['session'],a.get('transcript')}-{None}: arms.setdefault(a['id'],{}).setdefault(name,a['arm'])
    signatures=by_signature(sessions)
    members,by_line={},{}
    for key,hits,keys in group(signatures,family):
        for k in keys: members[fix_id(k)]=(key,hits)
        by_line[norm(family(key)[1]) if family(key)[0]=='line' else None]=(key,hits)
    by_line.pop(None,None)
    main=[s for s in sessions if s.source=='claude-code' and '/' not in s.id]
    rows=[]
    for fid,assigned in arms.items():
        entry=state['fixes'].get(fid) or state['retired'].get(fid) or {}
        key,hits=members.get(fid) or by_line.get(norm(entry.get('line'))) or (tuple(entry['key']) if entry.get('key') else None,{})
        tools={x.tool for steps in hits.values() for x in steps}
        tried=exposure(key,tools or None) if key else None
        count={arm:{'assigned':0,'tried':0,'hit':0} for arm in ('shown','withheld')}
        for s in main:
            arm=assigned.get(s.id)
            if not arm: continue
            hit=(s.source,s.id) in hits
            count[arm]['assigned']+=1;count[arm]['hit']+=hit
            if tried: count[arm]['tried']+=hit or any(tried(x) for x in s.steps)
        side=lambda basis:[(count[arm]['hit'],count[arm][basis]) for arm in ('shown','withheld')]
        rows.append({'id':fid,'line':entry.get('line'),'counts':count,
                     'among_tried':compare(*side('tried'),minimum) if tried else None,
                     'among_assigned':compare(*side('assigned'),minimum)})
    return {'lessons':rows,'minimum':minimum,'assignments':sum(len(v) for v in arms.values())}


def render(data,enabled):
    out=['Effect of each lesson, from the randomized holdout: sessions that hit the mistake / sessions counted']
    if not data['lessons']:
        out.append('No session has been assigned yet.' if enabled else
                   'The holdout is off, so there is nothing to compare. Turn it on with: orchestra-review holdout enable')
        return '\n'.join(out)
    pct=lambda x:f'{x:+.0%}'
    def line(label,c):
        rate=lambda s:f"{s['hit']}/{s['sessions']}"+(f" ({s['hit']/s['sessions']:.0%})" if s['sessions'] else '')
        text=f"    {label}: shown {rate(c['shown'])}, withheld {rate(c['withheld'])}"
        if c['difference'] is not None:
            text+=f" · difference {pct(c['difference'])} (95% interval {pct(c['interval'][0])} to {pct(c['interval'][1])}) · Fisher exact p = {c['p_value']:.3f}"
        return text+f" — {c['verdict']}"
    for row in data['lessons']:
        out.append(f"  [{row['id']}] {row['line'] or '(line no longer known)'}")
        if row['among_tried']: out.append(line('sessions that tried the action',row['among_tried']))
        else: out.append('    sessions that tried the action: unknown, the mistake is not in these logs')
        out.append(line('all assigned sessions',row['among_assigned']))
    out+=['',
          'How to read this:',
          '  - A negative difference means fewer mistakes when the lesson was shown.',
          f"  - No verdict is given below {data['minimum']} sessions in each group. With one in five sessions withheld, that takes a while.",
          '  - "Tried the action" is decided after the session saw the lesson, so that row is not purely random: a lesson',
          '    that stops sessions trying at all removes them from it. "All assigned sessions" is purely random but diluted.',
          '  - Interval: Newcombe hybrid score (Wilson). No correction for testing several lessons at once.',
          '  - Only main Claude Code sessions count, not subagents. This is one person\'s sessions on one machine.']
    return '\n'.join(out)
