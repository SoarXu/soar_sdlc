"""Local QMS QA deployment on the Windows Jenkins node. Requires pywin32."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

import win32api
import win32com.client
import win32con
import win32event
import win32process


HOST = '127.0.0.1'
PORT = 7900
PACKAGE = r'http://127[.]0[.]0[.]1:8081/job/QMS-CI-Package/([1-9][0-9]*)/artifact/(QMS-([0-9]+)-([a-f0-9]{8})[.]zip)'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf8', delete=False) as tmp:
        tmp.write(text)
    try:
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def package(base, env):
    url = re.fullmatch(PACKAGE, env['ARTIFACT_URL'])
    deployment = env['SDLC_DEPLOYMENT_ID']
    version = env['SDLC_VERSION']
    commit = env['COMMIT_SHA']
    require(env['SDLC_ENVIRONMENT'] == 'QMS-QA' and env['SDLC_ACTION'] in ('deploy', 'rollback'),
            'Invalid environment or action')
    require(re.fullmatch('[1-9][0-9]{0,18}', deployment) and re.fullmatch('[a-f0-9]{40}', commit)
            and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._+-]{0,99}', version), 'Invalid deployment ID, SHA or version')
    require(url and url[1] == url[3] and url[4] == commit[:8], 'Invalid QMS package URL')
    archive = base / 'Jenkins/.jenkins/jobs/QMS-CI-Package/builds' / url[1] / 'archive' / url[2]
    require(archive.stat().st_size <= 16 * 1024 * 1024, 'Oversized QMS demo archive')
    data = archive.read_bytes()
    require(sha(data) == env['ARTIFACT_SHA256'], 'SHA256 mismatch')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        require(z.comment == commit.encode() and sorted(z.namelist()) == ['README.md', 'main.py']
                and sum(f.file_size for f in z.infolist()) <= 16 * 1024 * 1024, 'Unexpected QMS demo archive')
        files = {name: z.read(name) for name in z.namelist()}
    return {'id': deployment, 'version': version, 'digest': sha(data), 'main': sha(files['main.py'])}, files


def release(qa, info):
    return qa / 'releases' / info['id']


def current(qa):
    marker = qa / 'current.txt'
    if not marker.exists():
        return None
    target = Path(marker.read_text(encoding='utf8').strip())
    require(target.parent == qa / 'releases' and re.fullmatch('[1-9][0-9]*', target.name),
            'Unexpected QMS current directory')
    info = json.loads((qa / f'run-{target.name}.json').read_text(encoding='utf8'))
    require(info['id'] == target.name and sha((target / 'main.py').read_bytes()) == info['main'],
            'Current QMS release changed on disk')
    return info


def stage(qa, info, files):
    target = release(qa, info)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            for name, data in files.items():
                (Path(tmp) / name).write_bytes(data)
            Path(tmp).rename(target)
    require(all((target / name).read_bytes() == data for name, data in files.items()),
            'Deployment directory already contains different files')


def listener(port):
    wmi = win32com.client.GetObject('winmgmts:root/StandardCimv2')
    rows = list(wmi.ExecQuery(f'SELECT OwningProcess,LocalAddress FROM MSFT_NetTCPConnection '
                              f'WHERE State=2 AND LocalPort={int(port)}'))
    if not rows:
        return None
    require(len(rows) == 1 and rows[0].LocalAddress == HOST, f'Port {port} has an unmanaged listener')
    return int(rows[0].OwningProcess)


def birth(handle):
    return win32process.GetProcessTimes(handle)['CreationTime'].isoformat()


def command(qa, info, port):
    script = 'main.py' if info.get('manual') else str(release(qa, info) / 'main.py')
    return [sys.executable, '-I', '-B', '-X', 'utf8', script, '--serve', '--port', str(port),
            '--version', info['version']]


@contextmanager
def managed_process(qa, port, previous, pid):
    require(previous and previous['pid'] == pid, f'Port {port} belongs to an unmanaged process')
    # Keep the handle open through validation and exit, so PID reuse cannot hit a different process.
    access = win32con.PROCESS_QUERY_INFORMATION | win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE
    handle = win32api.OpenProcess(access, False, pid)
    try:
        proc = win32com.client.GetObject('winmgmts:').Get(f'Win32_Process.Handle="{pid}"')
        args = command(qa, previous, port)
        expected = subprocess.list2cmdline(args)
        quoted = '"' + args[0] + '" ' + subprocess.list2cmdline(args[1:])
        require(birth(handle) == previous['created'] and proc.ExecutablePath and Path(proc.ExecutablePath) == Path(sys.executable)
                and proc.CommandLine in (expected, quoted), 'QMS process identity changed, refusing to stop it')
        yield handle
    finally:
        handle.Close()


def stop_current(qa, port):
    pid = listener(port)
    if pid is None:
        return
    with managed_process(qa, port, current(qa), pid) as handle:
        win32api.TerminateProcess(handle, 0)
        require(win32event.WaitForSingleObject(handle, 5000) == win32event.WAIT_OBJECT_0, 'QMS did not stop')


def get(port, path):
    http = HTTPConnection(HOST, port, timeout=2)
    try:
        http.request('GET', path)
        response = http.getresponse()
        require(response.status == 200, f'{path} returned HTTP {response.status}')
        return response.read(65536).decode('utf8')
    finally:
        http.close()


def verify(port, version, pid):
    require(listener(port) == pid, 'Wrong process listening on the target port')
    status = json.loads(get(port, '/health'))
    require(status.get('status') == 'ok' and status.get('version') == version, 'Health/version mismatch')
    require(version in get(port, '/'), 'Homepage does not show the requested version')


def start(qa, info, port, *, trial=False):
    target = release(qa, info)
    require(sha((target / 'main.py').read_bytes()) == info['main'], 'QMS entry point changed')
    logs = qa / 'logs'
    logs.mkdir(exist_ok=True)
    log = logs / (info['id'] + ('-check.log' if trial else '-service.log'))
    # Pass only runtime settings to the server, never CI credentials or build handles.
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATH') if k in os.environ}
    info = {**info, 'manual': False}
    with log.open('ab') as output:
        process = subprocess.Popen(command(qa, info, port), cwd=target, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    keep = False
    try:
        deadline = time.monotonic() + 15
        while process.poll() is None and time.monotonic() < deadline:
            if listener(port) == process.pid:
                break
            time.sleep(0.2)
        require(process.poll() is None, f'QMS exited before serving HTTP. Check {log}')
        verify(port, info['version'], process.pid)
        if trial:
            print('Preflight OK:', info['version'], flush=True)
            return
        time.sleep(1)
        verify(port, info['version'], process.pid)
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION, False, process.pid)
        try:
            info.update(pid=process.pid, created=birth(handle))
        finally:
            handle.Close()
        atomic_write(qa / f"run-{info['id']}.json", json.dumps(info))
        atomic_write(qa / 'current.txt', str(target))
        keep = True
        print(f"HTTP 200 / and /health | {info['version']} | PID {process.pid} | http://{HOST}:{port}/", flush=True)
    finally:
        if not keep and process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


def run(env, port=PORT, phase='all'):
    base = Path(env['LOCALAPPDATA'])
    qa = base / 'QMS-QA'
    info, files = package(base, env)
    previous = current(qa)
    if previous:
        require(int(info['id']) >= int(previous['id']), 'Refusing a stale deployment ID')
        if info['id'] == previous['id']:
            require(all(info[k] == previous[k] for k in info), 'Deployment parameters changed on retry')
    stage(qa, info, files)
    print(env['SDLC_ACTION'], 'QMS-QA', info['id'], info['version'], env['COMMIT_SHA'][:8], flush=True)
    if phase != 'activate':
        with socket.socket() as probe:
            probe.bind((HOST, 0))
            test_port = probe.getsockname()[1]
        start(qa, info, test_port, trial=True)
        if phase == 'check':
            return
    if previous and previous['id'] == info['id'] and not previous.get('manual') and listener(port) == previous['pid']:
        with managed_process(qa, port, previous, previous['pid']):
            verify(port, info['version'], previous['pid'])
        print(f"Already serving {info['version']} | Verified PID {previous['pid']} | HTTP 200 / and /health")
        return
    stop_current(qa, port)
    try:
        start(qa, info, port)
    except Exception as error:
        if previous and listener(port) is None:
            start(qa, previous, port)
            raise RuntimeError(f"Deployment failed, restored {previous['version']}") from error
        raise


if __name__ == '__main__':
    run(os.environ, phase=sys.argv[1])
