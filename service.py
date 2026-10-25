"""Install/manage this bot as a macOS login service, without embedding its token."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys

from config import ROOT

LABEL = 'local.stickers-tg'
PLIST = Path.home() / 'Library' / 'LaunchAgents' / f'{LABEL}.plist'
DOMAIN = f'gui/{os.getuid()}'


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if action == 'install':
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        (ROOT / 'logs').mkdir(exist_ok=True)
        spec = {
            'Label': LABEL,
            'ProgramArguments': [str(ROOT / '.venv' / 'bin' / 'python'), str(ROOT / 'bot.py')],
            'WorkingDirectory': str(ROOT),
            'RunAtLoad': True,
            'KeepAlive': True,
            'ThrottleInterval': 15,
            'ProcessType': 'Background',
            'EnvironmentVariables': {
                'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin',
                'PYTHONUNBUFFERED': '1',
            },
            'StandardOutPath': str(ROOT / 'logs' / 'service.log'),
            'StandardErrorPath': str(ROOT / 'logs' / 'service-error.log'),
        }
        PLIST.write_bytes(plistlib.dumps(spec))
        PLIST.chmod(0o600)
        subprocess.run(['launchctl', 'bootout', DOMAIN, str(PLIST)], capture_output=True)
        subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(PLIST)], check=True)
        print(f'Service installed: {PLIST}')
    elif action == 'stop':
        subprocess.run(['launchctl', 'bootout', DOMAIN, str(PLIST)], check=True)
        print('Service stopped. To start it: .venv/bin/python service.py install')
    elif action == 'restart':
        subprocess.run(['launchctl', 'kickstart', '-k', f'{DOMAIN}/{LABEL}'], check=True)
        print('Service restarted.')
    elif action == 'status':
        result = subprocess.run(['launchctl', 'print', f'{DOMAIN}/{LABEL}'], capture_output=True, text=True)
        if result.returncode:
            print('Service is not loaded.')
            raise SystemExit(1)
        for line in result.stdout.splitlines():
            if any(key in line for key in ('state =', 'pid =', 'last exit code =')):
                print(line.strip())
    else:
        raise SystemExit('Usage: service.py install|status|restart|stop')


if __name__ == '__main__':
    main()
