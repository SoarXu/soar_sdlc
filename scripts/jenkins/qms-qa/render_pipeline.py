"""Print a self-contained Pipeline script for the local QMS-CD-QA Jenkins job."""
from pathlib import Path
import sys


def render():
    source = Path(__file__).with_name('deploy.py').read_text(encoding='utf8')
    source = source.replace('\\', '\\\\').replace("'''", "\\'\\'\\'")
    return """timeout(time: 5, unit: 'MINUTES') {
  node('built-in') {
    stage('校验制品并试运行 QMS') {
      writeFile file: 'qa.py', encoding: 'UTF-8', text: '''""" + source + """'''
      bat encoding: 'UTF-8', script: '@E:/miniforge3/python.exe -I -B -X utf8 qa.py check'
    }
    stage('切换版本并验证首页和健康检查') {
      bat encoding: 'UTF-8', script: '@E:/miniforge3/python.exe -I -B -X utf8 qa.py activate'
    }
  }
}
"""


if __name__ == '__main__':
    sys.stdout.buffer.write(render().encode('utf8'))
