"""Render the sandboxed InnovateX-CD-QA pipeline for Jenkins."""
from pathlib import Path


def render():
    source = Path(__file__).with_name('deploy.py').read_text(encoding='utf8')
    source = source.replace(chr(92), chr(92)*2).replace("'''", "\\'\\'\\'")
    return """timeout(time: 6, unit: 'MINUTES') {
  node('built-in') {
    stage('QA - verify packages and switch local services') {
      deleteDir()
      writeFile file: 'deploy.py', encoding: 'UTF-8', text: '''""" + source + """'''
      bat '@E:/miniforge3/python.exe -I -B -X utf8 deploy.py'
      archiveArtifacts artifacts: 'deployment.json'
    }
  }
}"""


if __name__ == '__main__':
    print(render())
