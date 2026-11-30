"""Bounded cleanup for a child launched in its own process session."""
import os
import signal
import subprocess
import time


def wait_owned_process(process,timeout,grace=15.):
    if os.getpgid(process.pid)!=process.pid:
        raise ValueError('Child must own its process group')
    try:
        return process.wait(timeout=timeout),False
    except subprocess.TimeoutExpired:
        try: os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError: pass
        deadline=time.monotonic()+grace
        while time.monotonic()<deadline:
            process.poll()
            try: os.killpg(process.pid,0)
            except ProcessLookupError: break
            time.sleep(min(.05,max(0.,deadline-time.monotonic())))
        # Descendants can survive after the wrapper exits; signal the owned group.
        try: os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        process.wait()
        return 124,True
