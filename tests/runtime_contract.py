"""Check the event wire format across the C# emitter and Python reader."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


with tempfile.TemporaryDirectory() as folder:
    log = Path(folder) / 'godot.log'
    with log.open('wb') as output:
        subprocess.run(['dotnet', 'run', '--no-build', '-c', 'Release', '--project', 'tests/csharp',
                        '--', '--observation-fixture'], stdout=output, check=True)
    proc = subprocess.run([sys.executable, '-I', 'tools/agent.py', 'observe', '--mod', 'Test',
                           '--require-reset', '--log', str(log)], capture_output=True)
    if proc.returncode:
        raise RuntimeError((proc.stdout, proc.stderr))
    result = json.loads(proc.stdout)['result']
    if (result['resets'] != 1 or len(result['patches']) != 2 or len(result['features']) != 2
            or result['installed']['patch_count'] != 2 or result['issues']):
        raise RuntimeError(result)
    print('Runtime observation contract passed')
