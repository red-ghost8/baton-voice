"""Runs inside the box, right before the training script, every time.

It tries to get out. If anything works that must not work, the training script is not started.

    box_check.py ANSWER_FD ROUTER LOCAL_PORT command...
"""
import errno
import os
import socket
import sys

NO_WAY = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EADDRNOTAVAIL}


def reaches(address, port):
    """Is there any way to this address? Only the kernel's own "no way there" counts as a no."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex((address, port)) not in NO_WAY


def problems(router, local_port):
    found = []
    if [name for _, name in socket.if_nameindex()] != ["lo"]:
        found.append("there is more than the loopback network")
    if reaches("1.1.1.1", 443):
        found.append("there is a way to the internet")
    if router != "-" and reaches(router, 80):
        found.append("there is a way to the home router")
    with socket.socket() as s:                   # the wrapper opened this port outside the box, only for this test
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", local_port)) == 0:
            found.append("it can reach programs on your PC")
    for folder, name in (("/home", "your home folder"), ("/srv/jarvis/app", "my own program"), ("/srv/jarvis/run", "my keys"),
                         ("/run", "the system's sockets"), ("/mnt", "your other drives")):
        if os.path.lexists(folder):
            found.append(f"it can see {name}")
    return found


if __name__ == "__main__":
    fd, router, local_port, *command = sys.argv[1:]
    found = problems(router, int(local_port))
    os.write(int(fd), ((" and ".join(found) or "ok") + "\n").encode())
    os.close(int(fd))
    if found:
        sys.exit("The box is not closed: " + " and ".join(found))
    os.execvp(command[0], command)               # becomes the training script, with the same process id
