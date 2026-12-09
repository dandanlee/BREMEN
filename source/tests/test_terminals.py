import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

from office.desktop import Bridge
from office.accounts import SubscriptionError
from office.terminals import Terminal, TerminalHub


def await_output(read, token, cursor=0):
    deadline = time.monotonic() + 5
    output = b""
    while time.monotonic() < deadline:
        value = read(cursor)
        cursor = value["cursor"]
        output += base64.b64decode(value["data"])
        if token in output:
            return output, cursor
        time.sleep(.015)
    raise AssertionError(f"Terminal did not print {token!r}: {output[-400:]!r}")


class TerminalTests(unittest.TestCase):
    def test_office_prompt_shift_arrows_delete_and_multiline(self):
        root=Path(__file__).resolve().parents[1]
        command=[sys.executable,"-B","-u","-c","from office.console import interactive_reader; import json; print('RESULT:'+json.dumps(interactive_reader()('TEST> '),ensure_ascii=False))"]
        env=dict(os.environ,PYTHONPATH=str(root),TERM="xterm-256color",PROMPT_TOOLKIT_NO_CPR_RESPONSE="1")
        cases=[("앞한글끝","\x1b[1;2D"*2+"\x7f","앞한"),("ABCD","\x1b[1;2D"*3+"\x1b[3~","A"),
               ("첫째\n둘째","\x1b[1;2A"+"\x7f","첫째")]
        for value,keys,expected in cases:
            with self.subTest(value=value),tempfile.TemporaryDirectory() as work:
                tty=Terminal(command,env,work,{});tty.resize(60,12)
                try:
                    _,cursor=await_output(tty.read,b"TEST>")
                    tty.write("\x1b[200~"+value+"\x1b[201~"+keys+"\r")
                    await_output(tty.read,("RESULT:"+json.dumps(expected,ensure_ascii=False)).encode(),cursor)
                finally:tty.close()

    def test_provider_card_rechecks_before_sending_a_new_turn(self):
        allowed=threading.Event()
        def check():
            if not allowed.is_set():raise SubscriptionError("구독 사용량 확인 필요")
        with tempfile.TemporaryDirectory() as work:
            command=[sys.executable,"-u","-c","print('READY');print('RECEIVED:'+input())"]
            terminal=Terminal(command,dict(os.environ),work,{},check_submit=check)
            try:
                _,cursor=await_output(terminal.read,b"READY")
                terminal.write("first\r")
                deadline=time.monotonic()+3
                while not terminal.read(cursor)["inputNotice"] and time.monotonic()<deadline:time.sleep(.01)
                notice=terminal.read(cursor)
                self.assertEqual(notice["inputNotice"]["message"],"구독 사용량 확인 필요")
                self.assertFalse(notice["data"])
                allowed.set()
                terminal.write("second\r")
                response,_=await_output(terminal.read,b"RECEIVED:second",cursor)
                self.assertNotIn(b"first",response)
            finally:terminal.close()

    @unittest.skipUnless(shutil.which("node") and Path("/bin/zsh").exists(),"Node and zsh required")
    def test_selection_keys_edit_the_actual_shell_input(self):
        with tempfile.TemporaryDirectory() as work:
            env=dict(os.environ,TERM="xterm-256color",LC_ALL="en_US.UTF-8",PROMPT="P> ",ZDOTDIR=work)
            terminal=Terminal(["/bin/zsh","-dfi"],env,work,{"id":"edit"})
            terminal.resize(36,12)
            try:
                script=Path(__file__).with_name("terminal_selection.js")
                with subprocess.Popen(["node",str(script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as client:
                    for line in client.stdout:
                        request=json.loads(line)
                        p=request["params"]
                        try:
                            result=terminal.read(p["cursor"]) if request["method"]=="read" else terminal.write(p["data"],p.get("editAt"))
                            response={"value":result}
                        except ValueError as exc:
                            response={"error":str(exc)}
                        client.stdin.write(json.dumps(response)+"\n")
                        client.stdin.flush()
                    self.assertEqual(client.wait(timeout=5),0)
            finally:
                terminal.close()

    def test_tty_output_wakes_client_and_preserves_order_and_no_echo(self):
        program=("import sys,termios; t=termios.tcgetattr(0); t[3]&=~termios.ECHO; "
                 "termios.tcsetattr(0,termios.TCSANOW,t); print('READY',flush=True); "
                 "print('RESULT:'+input(),flush=True)")
        ready=threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            terminal=Terminal([sys.executable,"-u","-c",program],dict(os.environ,PYTHONUTF8="1"),directory,{"id":"test"},ready.set)
            try:
                self.assertTrue(ready.wait(4))
                first,cursor=await_output(terminal.read,b"READY")
                ready.clear()
                for part in ("빠","른 ","입력","🙂","\r"):
                    self.assertTrue(terminal.write(part))
                self.assertTrue(ready.wait(3),"PTY output must wake the UI without a polling timer")
                result,end=await_output(terminal.read,"빠른 입력🙂".encode(),cursor)
                self.assertEqual(result.decode().strip(),"RESULT:빠른 입력🙂")
                self.assertEqual(terminal.read(end)["data"],"")
            finally:
                terminal.close()

    def test_controlling_tty_resize_and_incremental_output(self):
        with tempfile.TemporaryDirectory() as work:
            program = ("import os; print('READY', os.isatty(0), "
                       "os.tcgetpgrp(0)==os.getpgrp(), flush=True); input(); "
                       "w,h=os.get_terminal_size(0); print('SIZE',w,h,flush=True)")
            terminal = Terminal([sys.executable, "-u", "-c", program], dict(os.environ), work, {"id":"one"})
            try:
                first, cursor = await_output(terminal.read, b"READY True True")
                terminal.resize(113, 37)
                terminal.write("go\r")
                second, end = await_output(terminal.read, b"SIZE 113 37", cursor)
                self.assertNotIn(b"SIZE", first)
                self.assertNotIn(b"READY", second)
                self.assertEqual(terminal.read(end)["data"], "")
                self.assertEqual(terminal.process.wait(timeout=2), 0)
            finally:
                terminal.close()

    def test_bridge_cards_have_independent_processes_and_working_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            office = SimpleNamespace(directory=workspace, lock=threading.RLock(),
                        settings={"provider":"codex"}, profile=lambda key: {"id":key,"label":"Codex","kind":"codex"})
            bridge = Bridge.__new__(Bridge)
            bridge.office = office
            bridge.terminals = TerminalHub(office)
            try:
                cards = [bridge.request("terminalCreate", {"kind":"shell", "cwd":temp})
                         for _ in range(2)]
                a, b = [card["id"] for card in cards]
                self.assertNotEqual(a, b)
                self.assertEqual([v["number"] for v in cards], [1, 2])
                def read_card(key):
                    def reader(cursor):
                        return next(v for v in bridge.request("terminalPoll", {"cursors":{key:cursor}}) if v["id"]==key)
                    return reader
                for key, variable in ((a,"FIRST"),(b,"SECOND")):
                    bridge.request("terminalInput", {"id":key,"data":"printf 'CARD_%s\\n' "+variable+"\r"})
                left, _ = await_output(read_card(a), b"CARD_FIRST")
                right, offset = await_output(read_card(b), b"CARD_SECOND")
                self.assertNotIn(b"CARD_SECOND",left)
                self.assertNotIn(b"CARD_FIRST",right)
                bridge.request("terminalClose", {"id":a})
                bridge.request("terminalResize", {"id":b,"cols":94,"rows":28})
                bridge.request("terminalInput", {"id":b,"data":"stty size; pwd\r"})
                response, _ = await_output(read_card(b), temp.encode(), offset)
                self.assertIn(b"28 94",response)
                self.assertEqual([v["id"] for v in bridge.request("terminalPoll", {})],[b])
            finally:
                bridge.terminals.close()

    def test_foreground_interrupt_keeps_the_shell_and_target_size(self):
        with tempfile.TemporaryDirectory() as work:
            terminal = Terminal(["/bin/sh", "-i"], dict(os.environ, PS1="office-test> "), work, {})
            try:
                _, cursor = await_output(terminal.read,b"office-test> ")
                terminal.write("sleep 15\r")
                _, cursor = await_output(terminal.read,b"sleep 15",cursor)
                # Wait until the shell has given the separate foreground job the terminal.
                deadline = time.monotonic() + 2
                while os.tcgetpgrp(terminal.master)==terminal.process.pid and time.monotonic()<deadline:
                    time.sleep(.01)
                terminal.write("\x03")
                _, cursor = await_output(terminal.read,b"office-test> ",cursor)
                terminal.write("printf 'STILL_%s\\n' HERE\r")
                await_output(terminal.read,b"STILL_HERE",cursor)
            finally:
                terminal.close()
