"""Prints `orchestra-review effect`: per lesson, its line and how many sessions hit the mistake when it was shown
or withheld. The report holds no command or error text."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'.shared'))
import orchestra_glue as glue

if __name__=='__main__':
    print(glue.run('effect').rstrip('\n'))
