"""Wait for job assignment before starting any collector dependency."""
import argparse
import os
from pathlib import Path
import subprocess
import threading


def relay_stop(stream):
    """Use an explicit pipe rather than Node inheriting Windows stdin."""
    try:
        while part := os.read(0, 256):
            stream.write(part)
            stream.flush()
            if b'\n' in part:
                break
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('runtime','data','binding'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--identity-cache')
    args=parser.parse_args()
    # Unbuffered: do not consume a later stop message meant for the service.
    gate=b''
    while len(gate)<6:
        part=os.read(0,1)
        if not part:return 1
        gate+=part
        if part==b'\n':break
    if gate!=b'go\n':return 1
    root=Path(args.runtime)
    child=subprocess.Popen([str(root/'runtime/node.exe'),str(root/'tools/p2-session-service.cjs'),
        '--data',args.data,'--binding',args.binding,
        *(['--identity-cache', args.identity_cache] if args.identity_cache else [])],cwd=root,
        stdin=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    threading.Thread(target=relay_stop,args=(child.stdin,),daemon=True).start()
    return child.wait()

if __name__=='__main__':raise SystemExit(main())
