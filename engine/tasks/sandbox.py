"""Start one program with less access than the server has. Run as its own process:  python -I -S sandbox.py REPORT_FD < spec.json

This file deliberately imports nothing from DataFlowX. It forks; the child drops to the task user, sets resource limits,
applies Landlock (filesystem) and a seccomp filter (no network, no tracing, no mounting) and exec()s the program. The parent
stays as a "subreaper", so every process the task leaves behind is re-parented to it and killed when the task ends.
If a restriction that was asked for cannot be applied, the program is NOT started."""
import ctypes
import json
import os
import platform
import resource
import signal
import struct
import sys
import time

_libc = ctypes.CDLL(None, use_errno=True)

PR_SET_PDEATHSIG, PR_SET_SECCOMP, PR_SET_CHILD_SUBREAPER, PR_SET_NO_NEW_PRIVS = 1, 22, 36, 38
SYS_LANDLOCK_CREATE, SYS_LANDLOCK_ADD, SYS_LANDLOCK_RESTRICT = 444, 445, 446
O_PATH = 0o10000000

FS_EXECUTE, FS_WRITE_FILE, FS_READ_FILE, FS_READ_DIR = 1, 2, 4, 8
FS_TRUNCATE, FS_IOCTL_DEV = 1 << 14, 1 << 15
_FILE_RIGHTS = FS_EXECUTE | FS_WRITE_FILE | FS_READ_FILE | FS_TRUNCATE | FS_IOCTL_DEV
READ_RIGHTS = FS_EXECUTE | FS_READ_FILE | FS_READ_DIR

# (audit architecture, syscall numbers to refuse, socket syscall number)
_ARCH = {
    "x86_64": (0xC000003E, [101, 310, 311, 165, 166, 272, 308, 248, 249, 250, 321, 298, 425, 246, 175, 313, 176, 155, 161, 169, 167, 304, 323, 438], 41),
    "aarch64": (0xC00000B7, [117, 270, 271, 40, 39, 97, 268, 217, 218, 219, 280, 241, 425, 104, 105, 273, 106, 41, 51, 142, 224, 265, 282, 438], 198),
}


def landlock_abi():
    """0 when the kernel cannot restrict files."""
    v = _libc.syscall(SYS_LANDLOCK_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    return v if v > 0 else 0


def seccomp_supported():
    return platform.machine() in _ARCH and sys.platform.startswith("linux")


def _check(value, what):
    if value < 0:
        raise OSError(ctypes.get_errno(), f"{what}: {os.strerror(ctypes.get_errno())}")
    return value


def _prctl(*args):
    padded = list(args) + [0] * (5 - len(args))
    _check(_libc.prctl(*[a if not isinstance(a, int) else ctypes.c_ulong(a) for a in padded]), "prctl")


def landlock_ruleset(read_paths, write_paths):
    """Build the ruleset (still not enforced). Paths that do not exist are skipped; everything not listed is denied."""
    abi = landlock_abi()
    if not abi:
        raise OSError("Landlock is not available in this kernel")
    handled = (1 << 13) - 1                                  # ABI 1: the thirteen basic rights
    if abi >= 2:
        handled |= 1 << 13                                   # refer
    if abi >= 3:
        handled |= FS_TRUNCATE
    if abi >= 5:
        handled |= FS_IOCTL_DEV
    attr = struct.pack("Q", handled)
    if abi >= 4:
        attr += struct.pack("Q", 1 | 2)                      # TCP bind and connect: handled, never allowed
    if abi >= 6:
        attr += struct.pack("Q", 1 | 2)                      # no abstract unix sockets or signals to outside processes
    buf = ctypes.create_string_buffer(attr, len(attr))
    fd = _check(_libc.syscall(SYS_LANDLOCK_CREATE, buf, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0)), "landlock_create_ruleset")
    for paths, rights in ((read_paths, READ_RIGHTS), (write_paths, handled)):
        for p in paths:
            try:
                pfd = os.open(p, O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue
            allowed = rights & handled
            if not os.path.isdir(p):
                allowed &= _FILE_RIGHTS
            rule = ctypes.create_string_buffer(struct.pack("=Qi", allowed, pfd), 12)
            _check(_libc.syscall(SYS_LANDLOCK_ADD, ctypes.c_int(fd), ctypes.c_int(1), rule, ctypes.c_uint32(0)), f"landlock_add_rule {p}")
            os.close(pfd)
    return fd


def seccomp_filter(allow_network):
    """Refuse (EPERM) syscalls a task never needs; without network access also socket()."""
    arch, denied, sys_socket = _ARCH[platform.machine()]
    denied = list(denied) + ([] if allow_network else [sys_socket])
    ins = lambda code, jt, jf, k: struct.pack("HBBI", code, jt, jf, k & 0xFFFFFFFF)
    LD, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06
    KILL, ERRNO, ALLOW = 0x80000000, 0x00050000 | 1, 0x7FFF0000
    prog = [ins(LD, 0, 0, 4), ins(JEQ, 1, 0, arch), ins(RET, 0, 0, KILL), ins(LD, 0, 0, 0)]
    if platform.machine() == "x86_64":                       # the x32 calling convention would slip past the numbers below
        prog += [ins(JGE, 0, 1, 0x40000000), ins(RET, 0, 0, ERRNO)]
    for nr in denied:
        prog += [ins(JEQ, 0, 1, nr), ins(RET, 0, 0, ERRNO)]
    prog.append(ins(RET, 0, 0, ALLOW))
    raw = b"".join(prog)
    code = ctypes.create_string_buffer(raw, len(raw))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    fprog = Fprog(len(prog), ctypes.cast(code, ctypes.c_void_p))
    _check(_libc.prctl(PR_SET_SECCOMP, ctypes.c_ulong(2), ctypes.byref(fprog), ctypes.c_ulong(0), ctypes.c_ulong(0)), "seccomp")


def _descendants(root):
    children = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    data = f.read()
                state, ppid = data[data.rindex(b")") + 2:].split()[:2]
                if state != b"Z":
                    children.setdefault(int(ppid), []).append(int(name))
            except (OSError, ValueError):
                continue
    out, todo = [], [root]
    while todo:
        for child in children.get(todo.pop(), []):
            out.append(child)
            todo.append(child)
    return out


def _kill_all():
    for _ in range(50):
        found = _descendants(os.getpid())
        if not found:
            break
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.02)
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        pass


def _child(spec, err_fd):
    os.setsid()
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.umask(0o077)
    if spec.get("nice"):
        os.nice(int(spec["nice"]))                           # only ever lowers the priority
    ruleset = landlock_ruleset(spec["read"], spec["write"]) if spec["landlock"] else None
    os.chdir(spec["cwd"])
    limits = spec["limits"]
    switch = spec.get("uid") is not None and os.geteuid() == 0
    for name, value in (("RLIMIT_CORE", 0), ("RLIMIT_AS", limits["memory_mb"] << 20), ("RLIMIT_CPU", limits["cpu_seconds"]),
                        ("RLIMIT_FSIZE", limits["file_mb"] << 20), ("RLIMIT_NOFILE", 256),
                        ("RLIMIT_NPROC", limits["processes"] if switch else None)):     # per user: only meaningful for a task user
        if value is not None:
            key = getattr(resource, name)
            hard = resource.getrlimit(key)[1]
            value = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(key, (value, value))
    if switch:
        os.setgroups([])
        os.setgid(spec["gid"])
        os.setuid(spec["uid"])
    if os.geteuid() == 0:
        raise PermissionError("tasks are never run as root")
    _prctl(PR_SET_NO_NEW_PRIVS, 1)
    if ruleset is not None:
        _check(_libc.syscall(SYS_LANDLOCK_RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0)), "landlock_restrict_self")
    seccomp_filter(spec["network"])
    os.execve(spec["argv"][0], spec["argv"], spec["env"])


def main():
    report_fd = int(sys.argv[1])
    os.set_inheritable(report_fd, False)
    spec = json.load(sys.stdin)

    def report(**data):
        os.write(report_fd, json.dumps(data).encode())

    def stop(*_):
        _kill_all()
        report(stopped=True)
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    _prctl(PR_SET_CHILD_SUBREAPER, 1)
    _prctl(PR_SET_PDEATHSIG, signal.SIGTERM)                 # the server went away: stop the task
    r, w = os.pipe()                                         # close-on-exec: empty when exec succeeded
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            _child(spec, w)
        except BaseException as exc:                         # noqa: a child must never return into the parent's code
            os.write(w, f"{type(exc).__name__}: {exc}".encode()[:500])
        finally:
            os._exit(127)
    os.close(w)
    problem = os.read(r, 600).decode(errors="replace")
    _, status = os.waitpid(pid, 0)
    _kill_all()
    if problem:
        report(sandbox_error=problem)
    else:
        report(exit_code=os.waitstatus_to_exitcode(status))


if __name__ == "__main__":
    main()
