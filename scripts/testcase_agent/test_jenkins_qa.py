import os
import unittest
from unittest.mock import patch

import jenkins_qa


@patch.dict(os.environ, {"QA_TARGET": "https://qa.example.org"})
class JenkinsTests(unittest.TestCase):
    project = {"nodes": [dict(id=1, online=True, target="https://qa.example.org/")]}

    @patch("jenkins_qa.request")
    def test_wrong_target(self, request):
        request.return_value = {"nodes": [dict(id=1, online=True, target="https://prod.example.org")]}
        with self.assertRaises(SystemExit):
            jenkins_qa.run(1, 1, 2, [3], 1)
        request.assert_called_once_with("/projects/1")

    @patch("jenkins_qa.time.sleep")
    @patch("jenkins_qa.request")
    def test_poll(self, request, sleep):
        task = dict(id=10, node_id=1, run_id=2, case_id=3)
        for state, code in [("passed", 0), ("review", 1), ("blocked", 1), ("cancelled", 1)]:
            request.side_effect = [self.project, {"batch": "demo"},
                                   {"tasks": [dict(task, state="running")]},
                                   {"tasks": [dict(task, state=state)]}]
            self.assertEqual(jenkins_qa.run(1, 1, 2, [3], 10), code)
            request.assert_called_with("/projects/1?batch=demo")


if __name__ == "__main__":
    unittest.main()
