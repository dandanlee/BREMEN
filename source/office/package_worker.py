"""Single request in a user-launched generated application. No BREMEN credentials."""
import json
from pathlib import Path
import sys

def main():
    sys.path.insert(0,str(Path(__file__).resolve().parent/'project'))
    try:
        import backend
        data=backend.handle(json.loads(sys.stdin.buffer.read()))
        reply=json.dumps({'value':data},allow_nan=False)
    except Exception as exc:
        reply=json.dumps({'error':str(exc)[:1000] or type(exc).__name__})
    sys.stdout.buffer.write(reply.encode('utf8'))

if __name__=='__main__':main()
