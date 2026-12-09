"""Acquire the slave PTY as this new session's controlling terminal, then exec."""
import fcntl
import os
import signal
import sys
import termios

if __name__=="__main__":
    fcntl.ioctl(0,termios.TIOCSCTTY,0)
    os.tcsetpgrp(0,os.getpgrp())
    for sig in (signal.SIGINT,signal.SIGQUIT,signal.SIGTSTP,signal.SIGTTIN,signal.SIGTTOU,signal.SIGHUP,signal.SIGPIPE):
        signal.signal(sig,signal.SIG_DFL)
    args,env=sys.argv[1:],os.environ
    if args[0]=="--subscription":
        sys.exit("구독 한도 확인을 위해 BREMEN CLI를 사용해 주세요.")
    os.execvpe(args[0],args,env)
