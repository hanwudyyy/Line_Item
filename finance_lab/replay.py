import json
import sys
from pathlib import Path
from .core import DEMO, verify

if __name__ == '__main__':
    result=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    verify(DEMO.read_bytes(), result)
    print('复算一致',result['id'])
