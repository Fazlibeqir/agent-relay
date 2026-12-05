"""Everything that differs between Windows and Linux: finding tools, opening terminals, listing drives, processes, installing packages, starting the relay.
Standard library only. Windows is tested; the Linux branches are written to the same shape but have not been run on a Linux machine yet."""
import ctypes, json, os, pathlib, shutil, string, subprocess, sys, time

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0
HOME = pathlib.Path.home()


# ---------------------------------------------------------------- finding programs
def extra_bin_dirs():
    dirs = []
    if IS_WIN:
        for e in ("APPDATA", "LOCALAPPDATA"):
            v = os.environ.get(e)
            if v: dirs += [pathlib.Path(v) / "npm", pathlib.Path(v) / "Programs" / "Git" / "cmd"]
        dirs += [pathlib.Path(r"C:\Program Files\GitHub CLI"), pathlib.Path(r"C:\Program Files\Git\cmd"), pathlib.Path(r"C:\Program Files\nodejs")]
    else:
        dirs += [HOME / ".local" / "bin", HOME / ".npm-global" / "bin", HOME / ".opencode" / "bin", HOME / ".cargo" / "bin", HOME / "go" / "bin",
                 pathlib.Path("/usr/local/bin"), pathlib.Path("/snap/bin"), pathlib.Path("/opt/homebrew/bin")]
    return [d for d in dirs if d.is_dir()]


def which(name):
    """A program on PATH, or in the usual global-install folders (npm, ~/.local/bin, ...)."""
    hit = shutil.which(name)
    if hit: return hit
    exts = (".cmd", ".exe", ".bat", "") if IS_WIN else ("",)
    for d in extra_bin_dirs():
        for e in exts:
            c = d / (name + e)
            if c.is_file(): return str(c)
    return None


def glob_first(patterns):
    import glob
    for g in patterns:
        hits = sorted(glob.glob(g), reverse=True)
        if hits: return hits[0]
    return None


def run(found, args, timeout=20, cwd=None, stdin=None):
    """Run a found program and return (exit code, output text). Windows .cmd shims go through cmd.exe."""
    cmd = (["cmd.exe", "/c", found] if IS_WIN and found.lower().endswith((".cmd", ".bat")) else [found]) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd,
                       creationflags=NO_WINDOW, stdin=stdin if stdin is not None else subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def python_name():
    return "python" if IS_WIN else ("python3" if shutil.which("python3") else "python")


# ---------------------------------------------------------------- terminals
LINUX_TERMINALS = (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]), ("xfce4-terminal", ["-x"]),
                   ("mate-terminal", ["-x"]), ("kitty", []), ("alacritty", ["-e"]), ("xterm", ["-e"]))


def open_terminal(title, line, keep=True, cwd=None):
    """Open a visible terminal window that runs one command line and waits, so the person can watch and answer prompts. Returns (ok, message)."""
    if IS_WIN:
        tail = " & echo. & echo Finished. You can close this window. & pause" if keep else ""
        subprocess.Popen('start "%s" cmd /c "%s%s"' % (title, line, tail), shell=True, cwd=cwd)
        return True, ""
    script = line + ('; echo; echo "Finished. Press Enter to close this window."; read _' if keep else "")
    for term, flag in LINUX_TERMINALS:
        path = shutil.which(term)
        if path:
            subprocess.Popen([path] + flag + ["bash", "-c", script], cwd=cwd)
            return True, ""
    return False, "No terminal program was found. Open a terminal yourself and run: " + line


def open_terminal_keep_shell(title, line, cwd=None):
    """Like open_terminal but the window stays open as a shell afterwards (used for sign-in, where the tool may keep running)."""
    if IS_WIN:
        subprocess.Popen('start "%s" cmd /k "%s"' % (title, line), shell=True, cwd=cwd)
        return True, ""
    return open_terminal(title, line, True, cwd)


def quote(path):
    return '"%s"' % path if IS_WIN else "'%s'" % str(path).replace("'", "'\"'\"'")


# ---------------------------------------------------------------- packages
def package_manager():
    if IS_WIN: return "winget" if shutil.which("winget") else None
    for pm in ("apt-get", "dnf", "pacman", "zypper", "brew"):
        if shutil.which(pm): return pm
    return None


def install_line(spec):
    """spec: {'winget': id, 'apt': pkgs, 'dnf': pkgs, 'pacman': pkgs, 'script': shell line (any OS), 'npm': package}. Returns a command line for this machine, or ''."""
    if spec.get("npm"): return "npm install -g " + spec["npm"]
    pm = package_manager()
    if IS_WIN:
        if spec.get("winget") and pm == "winget": return "winget install -e --id %s --accept-package-agreements --accept-source-agreements" % spec["winget"]
        return spec.get("script_win", "")
    if pm == "apt-get" and spec.get("apt"): return "sudo apt-get install -y " + spec["apt"]
    if pm == "dnf" and spec.get("dnf"): return "sudo dnf install -y " + spec["dnf"]
    if pm == "pacman" and spec.get("pacman"): return "sudo pacman -S --noconfirm " + spec["pacman"]
    if pm == "brew" and spec.get("brew"): return "brew install " + spec["brew"]
    return spec.get("script", "")


# ---------------------------------------------------------------- drives
def drives():
    """Places a project could live: [{path, label, total, free, usedPct}] in GB. Windows: fixed drives. Linux: the home folder and real mounts."""
    out = []
    if IS_WIN:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if not mask & (1 << i): continue
            root = letter + ":\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) != 3: continue          # 3 = fixed disk (skips USB sticks, CD, network)
            try: u = shutil.disk_usage(root)
            except OSError: continue
            out.append(_drive(root, "Disk " + letter + ":", u))
    else:
        seen = set()
        try: mounts = [l.split() for l in open("/proc/mounts", encoding="utf-8")]
        except OSError: mounts = []
        cands = [str(HOME)] + [m[1] for m in mounts if len(m) > 2 and m[2] in ("ext4", "ext3", "xfs", "btrfs", "f2fs", "ntfs", "ntfs3", "exfat", "vfat", "zfs")
                               and not m[1].startswith(("/boot", "/snap", "/var/lib/docker"))]
        for c in cands:
            try: u = shutil.disk_usage(c); key = (u.total, u.free)
            except OSError: continue
            if key in seen and c != str(HOME): continue
            seen.add(key)
            out.append(_drive(c, "Home folder" if c == str(HOME) else c, u))
    return out


def _drive(path, label, u):
    gb = 1024 ** 3
    return {"path": path, "label": label, "totalGb": round(u.total / gb, 1), "freeGb": round(u.free / gb, 1), "usedPct": round(100 * (u.total - u.free) / max(u.total, 1))}


def recommended_drive(ds):
    """The drive with the most free space, ignoring ones that are nearly full (under 5 GB free or over 90 percent used) unless nothing else is left."""
    ok = [d for d in ds if d["freeGb"] >= 5 and d["usedPct"] <= 90] or ds
    return max(ok, key=lambda d: d["freeGb"]) if ok else None


def projects_root(drive_path):
    """Where projects go on a drive: <drive>Projects on Windows, <home>/Projects on Linux when the home folder was chosen, else <mount>/Projects."""
    return str(pathlib.Path(drive_path) / "Projects")


# ---------------------------------------------------------------- processes
def process_table():
    rows = {}
    if IS_WIN:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId)|$($_.ParentProcessId)|$($_.Name)|$($_.CommandLine)\" }"],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        for line in r.stdout.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                rows[int(parts[0])] = {"pid": int(parts[0]), "ppid": int(parts[1]), "name": parts[2], "cmd": parts[3]}
    else:
        r = subprocess.run(["ps", "-eo", "pid=,ppid=,comm=,args="], capture_output=True, text=True, timeout=30)
        for line in r.stdout.splitlines():
            parts = line.split(None, 3)
            if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
                rows[int(parts[0])] = {"pid": int(parts[0]), "ppid": int(parts[1]), "name": parts[2], "cmd": parts[3] if len(parts) > 3 else parts[2]}
    return rows


def kill_pid(pid):
    if IS_WIN: subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
    else:
        try: os.kill(pid, 9)
        except OSError: pass


# ---------------------------------------------------------------- limits for programs this app starts (#85)
BELOW_NORMAL = 0x00004000 if IS_WIN else 0


def lower_priority_kwargs():
    """Popen arguments that start a program at below-normal priority (Windows priority class, Linux nice 5) so the person's browser stays smooth; its children inherit it."""
    if IS_WIN: return {"creationflags": NO_WINDOW | BELOW_NORMAL}
    return {"start_new_session": True, "preexec_fn": lambda: os.nice(5)}


class KillOnClose:
    """A Windows Job Object that ends the process assigned to it, and everything that process started, when the last handle to the job closes: when close() is called, or when this app itself
    dies without cleaning up. Only for a process this app started (it takes the Popen). Windows only; elsewhere adopt() returns None and the caller relies on its own cleanup.
    A child the process started in the very first instant, before the assignment, is not in the job."""
    def __init__(self, handle, kernel32):
        self.handle, self.kernel32 = handle, kernel32

    @classmethod
    def adopt(cls, proc):
        if not IS_WIN: return None
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Counters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("Io", Counters), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        job = k.CreateJobObjectW(None, None)
        if not job: return None
        info = Extended()
        info.Basic.LimitFlags = 0x2000                       # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) or not k.AssignProcessToJobObject(job, int(proc._handle)):
            k.CloseHandle(job)
            return None
        return cls(job, k)

    def close(self):
        """Closing the job ends whatever of the tree is still running."""
        if self.handle:
            self.kernel32.CloseHandle(self.handle)
            self.handle = None


def relay_roots(rows, project, me):
    """The launcher of THIS project's relay: on Windows its PowerShell window process, on Linux the bash running the relay script in that folder."""
    key = str(pathlib.Path(project).resolve()).lower()
    out = []
    for p in rows.values():
        if p["pid"] == me: continue
        cmd = p["cmd"].lower()
        if IS_WIN:
            if p["name"].lower().startswith("powershell") and "relay-awake" in cmd and key in cmd: out.append(p["pid"])
        else:
            if "relay-" in cmd and ".sh" in cmd and key in cmd and p["name"] in ("bash", "sh", "systemd-inhibit", "nohup"): out.append(p["pid"])
    return out


def start_background(project, script):
    """Start the relay for a project without a visible window. Windows: relay-awake.ps1 (keeps the PC awake). Linux: bash, under systemd-inhibit when present."""
    proj = pathlib.Path(project)
    if IS_WIN:
        ps1 = proj / "relay-awake.ps1"
        try: knows_script = "$Script" in ps1.read_text(encoding="utf-8", errors="replace")
        except OSError: knows_script = False
        # the app has no console, so give the relay real handles: without them every program the tests start fails with "The handle is invalid"
        out = open(proj / "relay-console.log", "ab"); err = open(proj / "relay-console.err", "ab")
        subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps1)] + (["-Script", script] if knows_script else []) + ["-NoDashboard"],
                         cwd=str(proj), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        return
    inner = ["bash", "./" + script, str(proj)]
    if shutil.which("systemd-inhibit"): inner = ["systemd-inhibit", "--what=sleep:idle", "--why=Agent Relay is working"] + inner
    log = open(proj / "relay-console.log", "ab")
    subprocess.Popen(inner, cwd=str(proj), stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


DIALOGS = {}      # set by the app window: {"folder": fn(title), "file": fn(title)} using the window's own native dialogs


def pick_file(title="Choose a file"):
    if DIALOGS.get("file"):
        try: return {"ok": True, "path": DIALOGS["file"](title) or ""}
        except Exception as ex: return {"ok": False, "error": "The file picker failed (" + str(ex)[:80] + "). Type the path instead."}
    try:
        import tkinter
        from tkinter import filedialog
        r = tkinter.Tk(); r.withdraw(); r.attributes("-topmost", True)
        f = filedialog.askopenfilename(title=title, filetypes=[("Task lists", "*.md *.txt *.csv *.json *.yaml *.yml *.markdown"), ("All files", "*.*")])
        r.destroy()
        return {"ok": True, "path": f or ""}
    except Exception as ex:
        return {"ok": False, "error": "A file picker is not available here (" + str(ex)[:80] + "). Type the path instead."}


def pick_folder(title="Choose a folder"):
    if DIALOGS.get("folder"):
        try: return {"ok": True, "path": DIALOGS["folder"](title) or ""}
        except Exception as ex: return {"ok": False, "error": "The folder picker failed (" + str(ex)[:80] + "). Type the path instead."}
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk(); root.withdraw(); root.attributes("-topmost", True)
        d = filedialog.askdirectory(title=title)
        root.destroy()
        return {"ok": True, "path": d or ""}
    except Exception as ex:
        return {"ok": False, "error": "A folder picker is not available here (" + str(ex)[:80] + "). Type the path instead."}
