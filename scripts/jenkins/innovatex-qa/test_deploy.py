import json
import socket
import tempfile
import unittest
from pathlib import Path
import deploy


class SwitchTest(unittest.TestCase):
    def test_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as sock:
                sock.bind((deploy.HOST, 0))
                port = sock.getsockname()[1]
            deploy.PORTS['demo'] = port
            current = Path(tmp)/'current.json'

            def package(name, status):
                path = Path(tmp)/name
                path.mkdir()
                (path/'server.js').write_text(
                    "require('http').createServer((req,res)=>res.end(JSON.stringify({service:'demo',"
                    "status:'" + status + "'}))).listen(+process.env.PORT,process.env.HOST)")
                return dict(site='demo', physicalPath=str(path))

            old = package('first', 'ok')
            new = package('second', 'ok')
            bad = package('third', 'error')
            try:
                deploy.activate([(current, {}, old)])
                deploy.activate([(current, old, new)])
                pid = new['pid']
                with self.assertRaisesRegex(RuntimeError, 'Unhealthy'):
                    deploy.activate([(current, new, bad)])
                restored = json.loads(current.read_text())
                self.assertEqual(restored['physicalPath'], new['physicalPath'])
                self.assertNotEqual(restored['pid'], pid)
                self.assertEqual(deploy.listener(port), restored['pid'])
            finally:
                if current.exists():
                    deploy.stop(json.loads(current.read_text()), port)


if __name__ == '__main__':
    unittest.main()
