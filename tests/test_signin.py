"""signin.sh must be able to read the keyboard: run it in a pretend terminal with a stand-in Rivian library."""
import json
import os
import pty
import select
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RIVIAN = '''
class Rivian:
    _csrf_token, _app_session_token, user_session_token, otp_needed = "c", "a", "u", True
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def create_csrf_token(self): pass
    async def authenticate(self, email, pw): assert (email, pw) == ("me@example.test", "dummy")
    async def validate_otp(self, email, code): assert code == "123456"
'''


class SignIn(unittest.TestCase):
    def test_rivian_prompts_can_be_answered(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(os.path.join(HERE, "signin.sh"), d)
            os.makedirs(os.path.join(d, ".venv", "bin"))
            py = os.path.join(d, ".venv", "bin", "python")
            with open(py, "w") as f:
                f.write(f'#!/bin/sh\nPYTHONPATH="{d}/stub" exec "{sys.executable}" "$@"\n')
            os.chmod(py, 0o755)
            os.mkdir(os.path.join(d, "stub"))
            with open(os.path.join(d, "stub", "rivian.py"), "w") as f:
                f.write(RIVIAN)
            open(os.path.join(d, "solar_charger.py"), "w").close()

            pid, fd = pty.fork()
            if pid == 0:
                os.execv("/bin/zsh", ["zsh", os.path.join(d, "signin.sh"), "rivian"])
            seen, answers = b"", [(b"Rivian email: ", b"me@example.test\n"), (b"(hidden): ", b"dummy\n"),
                                  (b"from Rivian: ", b"123456\n")]
            end = time.time() + 30
            while time.time() < end:
                if select.select([fd], [], [], 0.5)[0]:
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    seen += chunk
                if answers and answers[0][0] in seen:
                    os.write(fd, answers.pop(0)[1])
            os.close(fd)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(status, 0, seen.decode(errors="replace"))
            with open(os.path.join(d, ".secrets", "rivian.json")) as f:
                self.assertEqual(json.load(f)["user_session_token"], "u")


if __name__ == "__main__":
    unittest.main()
