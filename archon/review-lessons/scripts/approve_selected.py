"""Approves the lessons the answer chose, by their real ids, and leaves every other one pending."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'.shared'))
import orchestra_glue as glue

if __name__=='__main__':
    chosen=glue.selected(glue.binding('decisions'),glue.binding('lessons'))
    ids,changed=glue.still_offered(chosen,json.loads(glue.run('pending','--json'))) if chosen else ([],[])
    results=glue.outcomes(glue.run('approve',*ids,check=False)) if ids else {}
    left=len(json.loads(glue.run('pending','--json')))
    print(json.dumps(glue.approval(ids,changed,results,left)))
