import hashlib, io, json, os, re, subprocess, zipfile
from pathlib import Path

import time
from http.client import HTTPConnection
import win32api
import win32com.client
import win32con
import win32event
import win32process

HOST = '127.0.0.1'
PORTS = {'inventory-service': 8101, 'meeting-service': 8102, 'notice-service': 8103}
NODE = Path('C:/Program Files/nodejs/node.exe')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def listener(port):
    wmi = win32com.client.GetObject('winmgmts:root/StandardCimv2')
    rows = list(wmi.ExecQuery(f'SELECT OwningProcess,LocalAddress FROM MSFT_NetTCPConnection '
                              f'WHERE State=2 AND LocalPort={port}'))
    if not rows:
        return None
    require(len(rows) == 1 and rows[0].LocalAddress == HOST, f'Unmanaged listener on {port}')
    return int(rows[0].OwningProcess)


def command(info):
    return [str(NODE), str(Path(info['physicalPath']) / 'server.js')]


def stop(info, port):
    pid = listener(port)
    if not pid:
        return
    require(pid == info.get('pid'), f'Unmanaged process on {port}')
    handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.SYNCHRONIZE |
                                  win32con.PROCESS_TERMINATE, False, pid)
    try:
        proc = win32com.client.GetObject('winmgmts:').Get(f'Win32_Process.Handle="{pid}"')
        require(win32process.GetProcessTimes(handle)['CreationTime'].isoformat() == info['created']
                and proc.CommandLine == subprocess.list2cmdline(command(info))
                and Path(proc.ExecutablePath) == NODE and listener(port) == pid, 'Process identity changed')
        win32api.TerminateProcess(handle, 0)
        require(win32event.WaitForSingleObject(handle, 5000) == 0, 'Stop timeout')
    finally:
        handle.Close()


def start(info, port):
    target = Path(info['physicalPath'])
    child = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATH') if k in os.environ}
    child.update(HOST=HOST, PORT=str(port))
    with (target/'service.log').open('ab') as log:
        p = subprocess.Popen(command(info), cwd=target, env=child, stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 10
        while p.poll() is None and time.monotonic() < deadline:
            if listener(port) == p.pid:
                break
            time.sleep(.2)
        require(p.poll() is None and listener(port) == p.pid, f'Start failed on {port}')
        conn = HTTPConnection(HOST, port, timeout=3)
        try:
            conn.request('GET', '/health')
            response = conn.getresponse()
            data = json.loads(response.read(4096))
            require(response.status == 200 and data.get('status') == 'ok'
                    and data.get('service') == info['site'], 'Unhealthy service')
        finally:
            conn.close()
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION, False, p.pid)
        try:
            info.update(pid=p.pid, created=win32process.GetProcessTimes(handle)['CreationTime'].isoformat(),
                        url=f'http://{HOST}:{port}/')
        finally:
            handle.Close()
        require(p.poll() is None and listener(port) == p.pid, 'Process exited after health check')
        print('Healthy', info['site'], info['url'], p.pid, flush=True)
        return p
    except Exception:
        if p.poll() is None:
            p.terminate()
            p.wait(5)
        raise


def save(path, info):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(info, indent=2))
    tmp.replace(path)


def activate(plans):
    changed = []
    try:
        for current, old, new in plans:
            port = PORTS[new['site']]
            stop(old, port)
            changed.append((current, old, new))
            start(new, port)
            save(current, new)
    except Exception as exc:
        for current, old, new in reversed(changed):
            try:
                port = PORTS[new['site']]
                if new.get('pid'):
                    stop(new, port)
                if old:
                    start(old, port)
                    save(current, old)
                else:
                    current.unlink(missing_ok=True)
            except Exception as failure:
                exc.add_note(f"Restore failed for {current}: {failure}")
        raise
 

def main():
    env = os.environ
    if env.get('SDLC_ENVIRONMENT') != 'QA' or env.get('SDLC_ACTION') not in ('deploy','rollback') or not env.get('SDLC_DEPLOYMENT_ID'):
        raise ValueError('Expected QA deployment metadata')
    raw = env.get('ARTIFACTS_JSON','').strip()
    if raw:
        items = json.loads(raw)
    else:
        items = [{'service': '', 'artifact': env['ARTIFACT_URL'].rsplit('/',1)[-1], 'url': env['ARTIFACT_URL'], 'sha256': env['ARTIFACT_SHA256'], 'commit_sha': env['COMMIT_SHA']}]
    if not isinstance(items, list) or not items or len(items) > len(PORTS):
        raise ValueError('ARTIFACTS_JSON must contain one or more artifacts')
    home = Path(env['JENKINS_HOME'])
    plans = []
    results = []
    for item in items:
        service = str(item.get('service',''))
        artifact = str(item.get('artifact',''))
        url = str(item.get('url',''))
        digest_expected = str(item.get('sha256',''))
        commit = str(item.get('commit_sha',''))
        match = re.fullmatch(r'http://127\.0\.0\.1:8081/job/InnovateX-CI-Package/([1-9][0-9]*)/artifact/(InnovateX-((?:inventory|meeting|notice)-service)-[1-9][0-9]*-([a-f0-9]{40})\.zip)', url)
        if not match or match[2] != artifact or match[4] != commit or (raw and match[3] != service):
            raise ValueError('Unexpected artifact URL, service, or revision')
        build, filename = match.group(1), match.group(2)
        service = match[3]
        require(filename == f'InnovateX-{service}-{build}-{commit}.zip', 'Build mismatch')
        require(all(r['site'] != service for r in results), 'Duplicate service')
        blob = (home/'jobs'/'InnovateX-CI-Package'/'builds'/build/'archive'/filename).read_bytes()
        digest = hashlib.sha256(blob).hexdigest()
        if digest != digest_expected:
            raise ValueError('SHA256 mismatch for '+service)
        site = home/'InnovateX-IIS-Sim'/'QA'/service
        current = site/'current.json'
        old = json.loads(current.read_text()) if current.exists() else {}
        if env['SDLC_ACTION'] == 'rollback' and digest != old.get('previous_sha256'):
            raise ValueError('Rollback target must be previous package of '+service)
        target = site/'releases'/('cd-'+env['BUILD_NUMBER'])
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            names = sorted(archive.namelist())
            if names != ['README.md','package.json','server.js']:
                raise ValueError('Unexpected ZIP contents for '+service)
            target.mkdir(parents=True, exist_ok=False)
            for name in names:
                (target/name).write_bytes(archive.read(name))
        probe = """
    const server = require('./server.js')
    server.listen(0, '127.0.0.1', async () => {
      try {
        const res = await fetch('http://127.0.0.1:' + server.address().port + '/health')
        const data = await res.json()
        if (!res.ok || data.status !== 'ok' || data.service !== process.argv[1]) throw Error('Unhealthy')
        console.log('Health OK', data.service)
      } finally { server.close() }
    })
    """
        subprocess.run(['C:/Program Files/nodejs/node.exe','-e',probe,service], cwd=target, timeout=20, check=True)
        report = dict(site=service, environment='QA', simulated=True, physicalPath=str(target), sha256=digest,
                      commit=commit, ci=build, deployment=env['SDLC_DEPLOYMENT_ID'], action=env['SDLC_ACTION'],
                      previous_sha256=old.get('sha256'), previous_path=old.get('physicalPath'))
        plans.append((current, old, report))
        results.append(report)
    activate(plans)
    summary = {'environment':'QA','simulated':True,'deployment':env['SDLC_DEPLOYMENT_ID'],'version':env.get('SDLC_VERSION'),
               'action':env['SDLC_ACTION'],'services':results,'service_count':len(results),'success':True}
    Path('deployment.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))

if __name__ == '__main__':
    main()
