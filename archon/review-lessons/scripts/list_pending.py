"""Records new proposals (`sync --review` writes no instruction file) and prints what is waiting, without evidence."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'.shared'))
import orchestra_glue as glue

if __name__=='__main__':
    glue.run('sync','--review')
    print(json.dumps(glue.offer(json.loads(glue.run('pending','--json')))))
