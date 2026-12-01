import getpass, os, re, shlex, shutil, subprocess, sys, tempfile
from pathlib import Path
from dataclasses import dataclass, field
from PySide6.QtCore import (
    Qt, QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QObject,
    Signal, QThread, QTimer, QDate, QEvent,
)
from PySide6.QtGui import (
    QPainter, QColor, QTextCursor, QTextDocument, QKeySequence, QShortcut,
    QIcon,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCalendarWidget, QCheckBox,
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSpinBox,
    QSplitter, QStackedWidget, QTableView, QTableWidget,
    QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget, QWizard, QWizardPage, QTimeEdit, QToolButton, QTextBrowser,
    QMenu,
)
from shiboken6 import delete as delete_qobject

APP = "Task Scheduler"
COLS = ["Name", "Status", "Trigger / Schedule", "Startup", "Source", "User"]

class _WheelSafeComboBox(QComboBox):
    def wheelEvent(self,_event):
        _event.ignore()

QComboBox = _WheelSafeComboBox

@dataclass
class Task:
    name: str
    source: str
    status: str = "Unknown"
    user: str = ""
    description: str = ""
    command: str = ""
    schedule: str = ""
    location: str = ""
    kind: str = ""
    enabled: bool | None = None
    details: dict = field(default_factory=dict)

SYSTEMD_KINDS = {"service", "timer", "user-service", "user-timer"}

FIELD_HELP = {
    ("Unit", "After"): "Orders this unit after another unit if both are starting. It does not pull the other unit in.",
    ("Unit", "Wants"): "Starts the named unit alongside this one, but failure of that unit does not fail this unit.",
    ("Unit", "Requires"): "Stronger dependency than Wants. If a required unit fails to start, this unit will not start.",
    ("Unit", "ConditionPathExists"): "Starts only when this path currently exists. Prefix with ! to require it to be absent.",
    ("Service", "Type"): "How systemd decides that a service has started: simple returns immediately; oneshot runs once; notify waits for readiness; forking expects a daemon to fork.",
    ("Service", "ExecStartPre"): "Command run before the main process. A failure normally prevents ExecStart from running.",
    ("Service", "ExecStartPost"): "Command run after systemd has considered the service started.",
    ("Service", "WorkingDirectory"): "Working directory inherited by the service process.",
    ("Service", "Environment"): "One KEY=value assignment per line, passed to the service process.",
    ("Service", "EnvironmentFile"): "Path to a file containing environment assignments. Prefix with - to ignore a missing file.",
    ("Service", "Restart"): "When systemd should restart the main process after it exits. on-failure is the usual daemon policy.",
    ("Service", "RestartSec"): "Delay before an automatic restart; accepts values such as 100ms, 5s, or 1min.",
    ("Service", "TimeoutStartSec"): "Maximum time allowed for startup before systemd reports failure.",
    ("Service", "TimeoutStopSec"): "Maximum time allowed for shutdown before remaining processes are killed.",
    ("Service", "KillMode"): "Which processes are killed on stop: control-group is safest for service-owned children; process only kills the main PID.",
    ("Service", "SuccessExitStatus"): "Extra exit codes or signals that count as successful completion for restart and status handling.",
    ("Service", "StandardOutput"): "Destination for stdout. journal makes output visible in this app's Summary tab.",
    ("Service", "StandardError"): "Destination for stderr. journal or inherit is normally the least surprising choice.",
    ("Service", "SyslogIdentifier"): "Identifier prepended to journal log messages for this service.",
    ("Service", "User"): "Account used to run the service process.",
    ("Service", "Group"): "Primary group used to run the service process.",
    ("Service", "Nice"): "Process scheduling priority from -20 (highest) to 19 (lowest).",
    ("Service", "UMask"): "Default permission mask applied to files created by the service.",
    ("Service", "LimitNOFILE"): "Maximum number of open file descriptors available to the process.",
    ("Service", "PrivateTmp"): "Gives the service a private /tmp and /var/tmp namespace.",
    ("Service", "ProtectSystem"): "Restricts writes to operating-system directories: yes, full, or strict.",
    ("Service", "ProtectHome"): "Restricts access to /home, /root, and /run/user.",
    ("Service", "NoNewPrivileges"): "Prevents the process and children from gaining extra privileges.",
    ("Install", "WantedBy"): "Target that pulls this service in when enabled. multi-user.target means normal non-graphical boot; graphical.target means graphical boot.",
    ("Install", "RequiredBy"): "Target which strongly requires this unit when it is enabled.",
    ("Install", "Alias"): "Additional unit names that refer to this unit.",
}

SERVICE_PRESETS = {
    "Custom": {},
    "Start a program at boot": {
        ("Service", "Type"): "simple", ("Unit", "After"): "network.target",
        ("Service", "Restart"): "on-failure", ("Install", "WantedBy"): "multi-user.target",
    },
    "Run once at boot": {
        ("Service", "Type"): "oneshot", ("Service", "Restart"): "no",
        ("Install", "WantedBy"): "multi-user.target",
    },
    "Network daemon": {
        ("Service", "Type"): "simple", ("Unit", "Wants"): "network-online.target",
        ("Unit", "After"): "network-online.target", ("Service", "Restart"): "on-failure",
        ("Install", "WantedBy"): "multi-user.target",
    },
    "User application": {
        ("Service", "Type"): "simple", ("Service", "Restart"): "on-failure",
        ("Install", "WantedBy"): "default.target",
    },
}

def friendly_unit_name(name):
    return re.sub(r"\.(service|timer)$", "", name)

def readable_unit_state(state):
    if state in ("enabled", "enabled-runtime"): return "Enabled"
    if state in ("disabled", "masked", "indirect"): return state.title()
    if state == "static": return "Static (dependency-controlled)"
    if state: return state.title()
    return ""

def readable_active_state(state):
    return "Running" if state in ("active", "activating", "reloading") else ""

def read_unit_value(ctl, unit, prop, context=None):
    executor=context.run if context else run
    value, _, _ = executor(ctl + ["show", unit, "-p", prop, "--value"])
    return value

def read_unit_execstart(ctl, unit, context=None):
    executor=context.run if context else run
    output, _, rc = executor(ctl + ["show", unit, "-p", "ExecStart", "--property"])
    if rc or not output:
        return ""
    match=re.search(r"^ExecStart=(.+)$", output, re.MULTILINE)
    if not match:
        return ""
    value=match.group(1).strip()
    if value.startswith("{") and "; argv[]=" in value:
        argv=value.split("; argv[]=",1)[1].split(";",1)[0].strip()
        if argv:
            return argv
    if value.startswith("{"):
        return ""
    return value

def writable_unit_path(task):
    unit = task.details.get("Unit", "")
    if not unit:
        unit = Path(task.location).name
    if task.kind.startswith("user-"):
        return Path.home()/".config/systemd/user"/unit
    return Path("/etc/systemd/system")/unit

def executable(name):
    p = shutil.which(name)
    if not p:
        raise FileNotFoundError(f"'{name}' was not found. Install the required package and ensure it is in PATH.")
    return p

def run(args, input_text=None):
    try:
        p = subprocess.run(args, text=True, capture_output=True, input=input_text, timeout=12)
        return p.stdout.strip(), p.stderr.strip(), p.returncode
    except Exception as e:
        return "", str(e), 127

CRON_NAME_PREFIX="# LTS Name:"

def cron_name_for_lines(lines,index):
    if index>0:
        previous=lines[index-1].strip()
        if previous.startswith(CRON_NAME_PREFIX):
            name=previous[len(CRON_NAME_PREFIX):].strip()
            if name:
                return name
    return ""

def cron_name_comment(name):
    return f"{CRON_NAME_PREFIX} {name.strip()}"

class RemoteSession:
    def __init__(self, host, user, port=22, key_path="", password=""):
        self.host=host; self.user=user; self.port=port; self.key_path=key_path
        self._temp=tempfile.TemporaryDirectory(prefix="linux-task-scheduler-ssh-")
        self.socket=str(Path(self._temp.name)/"control")
        self.label=f"{user}@{host}:{port}" if user else f"{host}:{port}"
        self.destination=f"{user}@{host}" if user else host
        self.password=password
        self._process=None
        self._active_processes=set()
        self.cancelled=False
        self._privileged_prefix=None

    def privileged_prefix(self):
        if self._privileged_prefix is not None:
            return self._privileged_prefix
        uid,_,rc=self.run(["id","-u"])
        if rc==0 and uid.strip()=="0":
            self._privileged_prefix=[]
        elif rc==0:
            _,_,sudo_rc=self.run(["sh","-c","command -v sudo >/dev/null 2>&1"])
            self._privileged_prefix=["sudo","-n"] if sudo_rc==0 else []
        else:
            self._privileged_prefix=[]
        return list(self._privileged_prefix)

    def require_privilege_prefix(self):
        prefix=self.privileged_prefix()
        if prefix:
            return prefix
        uid,_,rc=self.run(["id","-u"])
        if rc==0 and uid.strip()=="0":
            return []
        raise RuntimeError(
            "This operation requires elevation, but the server has no sudo command "
            "and is not connected as root."
        )

    def base_args(self, master=False):
        args=["ssh","-o","ConnectTimeout=8","-o","ServerAliveInterval=15",
              "-o","ServerAliveCountMax=2","-o","StrictHostKeyChecking=accept-new",
              "-o","NumberOfPasswordPrompts=1","-o","LogLevel=ERROR",
              "-p",str(self.port),"-S",self.socket]
        if master:
            args += ["-M","-o","ControlPersist=600"]
        if self.key_path:
            args += ["-i",self.key_path]
        return args

    def connect(self):
        if not shutil.which("ssh"):
            raise RuntimeError("OpenSSH client is required. Install the openssh-client package.")
        env=os.environ.copy()
        if self.password:
            helper=Path(self._temp.name)/"askpass"
            helper.write_text('#!/bin/sh\nprintf "%s\\n" "$LTS_SSH_PASSWORD"\n')
            helper.chmod(0o700)
            env["SSH_ASKPASS"]=str(helper)
            env["SSH_ASKPASS_REQUIRE"]="force"
            env["LTS_SSH_PASSWORD"]=self.password
        self.cancelled=False
        self._process=subprocess.Popen(
            self.base_args(master=True)+["-o","BatchMode="+("no" if self.password else "yes"),
                                         self.destination,"exit"],
            text=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env=env,start_new_session=True,
        )
        try:
            stdout,stderr=self._process.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            self._process.terminate()
            try:
                stdout,stderr=self._process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                self._process.kill()
                stdout,stderr=self._process.communicate()
        result=subprocess.CompletedProcess(self._process.args,self._process.returncode,stdout,stderr)
        self._process=None
        if self.cancelled:
            raise RuntimeError("Connection cancelled.")
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "SSH connection failed.")
        self.password=""
        return self

    def cancel(self):
        self.cancelled=True
        for process in [self._process,*self._active_processes]:
            if process and process.poll() is None:
                process.terminate()

    def run(self,args,input_text=None):
        command=shlex.join([str(arg) for arg in args])
        return self._ssh(command,input_text)

    def shell(self,command,input_text=None):
        return self._ssh(command,input_text)

    def _ssh(self,command,input_text=None):
        if self.cancelled:
            return "","Connection cancelled.",130
        try:
            process=subprocess.Popen(
                self.base_args()+[self.destination,command],
                text=True,stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self._active_processes.add(process)
            try:
                stdout,stderr=process.communicate(input=input_text,timeout=8)
            except subprocess.TimeoutExpired:
                process.terminate()
                stdout,stderr=process.communicate(timeout=3)
            finally:
                self._active_processes.discard(process)
            return stdout.strip(),stderr.strip(),process.returncode
        except Exception as e:
            return "",str(e),127

    def read_text(self,path):
        out,err,rc=self.run(["cat",str(path)])
        if rc:
            raise RuntimeError(err or f"Could not read {path} on {self.label}.")
        return out

    def write_text(self,path,text,privileged=False):
        command=(self.require_privilege_prefix()+["tee",str(path)]) if privileged else ["tee",str(path)]
        _,err,rc=self.run(command,text)
        if rc:
            detail="Passwordless sudo is not configured for this account on the server." if privileged and "password" in err.lower() else err
            raise RuntimeError(detail or f"Could not write {path} on {self.label}.")

    def close(self):
        for process in [self._process,*self._active_processes]:
            if process and process.poll() is None:
                process.terminate()
        try:
            subprocess.Popen(
                self.base_args()+["-O","exit",self.destination],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,start_new_session=True,
            )
        except Exception:
            pass
        self._temp.cleanup()

class SshConnectionAnimation(QWidget):
    def __init__(self,parent=None,disconnect=False):
        super().__init__(parent)
        self.phase=0
        self.disconnect=disconnect
        self.timer=QTimer(self); self.timer.timeout.connect(self.tick)
        self.timer.start(140)
        self.setMinimumHeight(138)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,True)

    def tick(self):
        self.phase=(self.phase+1)%96
        self.update()

    def paintEvent(self,_event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing,False)
        width=self.width()
        black=QColor("#000000")
        white=QColor("#ffffff")
        navy=QColor("#000080")
        palette=self.palette()
        red=palette.color(palette.ColorRole.Mid).darker(160)
        marquee=red if self.disconnect else navy
        shadow=QColor("#808080")
        dark_shadow=QColor("#404040")
        desktop=QColor("#008080")
        y=14

        def raised_rect(x,y,w,h,fill):
            painter.fillRect(x,y,w,h,fill)
            painter.setPen(white)
            painter.drawLine(x,y,x+w-1,y)
            painter.drawLine(x,y,x,y+h-1)
            painter.setPen(dark_shadow)
            painter.drawLine(x,y+h-1,x+w-1,y+h-1)
            painter.drawLine(x+w-1,y,x+w-1,y+h-1)
            painter.setPen(shadow)
            painter.drawLine(x+1,y+h-2,x+w-2,y+h-2)
            painter.drawLine(x+w-2,y+1,x+w-2,y+h-2)

        def sunken_rect(x,y,w,h,fill):
            painter.fillRect(x,y,w,h,fill)
            painter.setPen(dark_shadow)
            painter.drawLine(x,y,x+w-1,y)
            painter.drawLine(x,y,x,y+h-1)
            painter.setPen(white)
            painter.drawLine(x,y+h-1,x+w-1,y+h-1)
            painter.drawLine(x+w-1,y,x+w-1,y+h-1)

        def pixel_computer(x):
            raised_rect(x,y,132,92,QColor("#c0c0c0"))
            painter.fillRect(x+8,y+8,116,64,black)
            painter.fillRect(x+12,y+12,108,56,desktop)
            painter.fillRect(x+18,y+18,45,7,navy)
            painter.fillRect(x+18,y+29,86,3,QColor("#bfe3e3"))
            painter.fillRect(x+18,y+36,66,3,QColor("#bfe3e3"))
            painter.fillRect(x+18,y+47,34,12,QColor("#c0c0c0"))
            painter.fillRect(x+22,y+51,8,4,QColor("#ffff00"))
            painter.fillRect(x+34,y+51,14,4,navy)
            painter.fillRect(x+116,y+76,6,6,QColor("#00ff00"))
            painter.fillRect(x+58,y+92,16,12,QColor("#808080"))
            raised_rect(x+30,y+104,72,10,QColor("#c0c0c0"))

        pixel_computer(16)
        pixel_computer(width-148)

        start=160
        finish=width-176
        span=max(1,finish-start)
        center_y=y+46

        for dot_x in range(start,finish,18):
            painter.drawPoint(dot_x,center_y-9)
            painter.drawPoint(dot_x,center_y-7)

        # Win95-style marquee progress blocks.
        progress_y=center_y-1
        sunken_rect(start,progress_y,max(120,span),18,white)
        block=(self.phase/96)*max(1,span-14)
        block_x=int(start+3+block)
        painter.fillRect(block_x,progress_y+3,14,12,marquee)

class ConnectWorker(QObject):
    finished = Signal(object,object,str)
    def __init__(self,session):
        super().__init__()
        self.session=session
    def run(self):
        try:
            self.session.connect()
            rows=discover(self.session)
            self.finished.emit(self.session,rows,"")
        except Exception as e:
            self.finished.emit(None,[],str(e))

class ConnectionBridge(QObject):
    completed = Signal(object,object,str)
    def __init__(self):
        super().__init__()
    def receive(self,connected,rows,error):
        self.completed.emit(connected,rows,error)

class ConnectingDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connecting to Server")
        self.setFixedSize(620,292)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        layout=QVBoxLayout(self)
        title=QLabel("Connecting to server and refreshing its tasks…")
        title.setStyleSheet("font-weight:bold;font-size:11pt")
        layout.addWidget(title)
        message=QLabel("Please wait while the SSH connection is established.")
        message.setContentsMargins(8,6,8,0)
        layout.addWidget(message)
        self.animation=SshConnectionAnimation(self)
        layout.addWidget(self.animation,1)
        self.detail=QLabel("Establishing SSH control connection…")
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.setContentsMargins(4,0,4,4)
        layout.addWidget(self.detail)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.request_cancel)
        layout.addWidget(buttons)
        self.cancel_requested=False

    def request_cancel(self):
        self.cancel_requested=True
        self.detail.setText("Cancelling connection…")
    def closeEvent(self,event):
        if not self.cancel_requested:
            self.request_cancel()
        event.ignore()

class DisconnectingDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Disconnecting")
        self.setFixedSize(620,292)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        layout=QVBoxLayout(self)
        title=QLabel("Disconnecting from server…")
        title.setStyleSheet("font-weight:bold;font-size:11pt")
        layout.addWidget(title)
        message=QLabel("Please wait while the SSH connection is closed.")
        message.setContentsMargins(8,6,8,0)
        layout.addWidget(message)
        self.animation=SshConnectionAnimation(self,disconnect=True)
        layout.addWidget(self.animation,1)
        detail=QLabel("Closing SSH control connection…")
        detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail.setContentsMargins(4,0,4,4)
        layout.addWidget(detail)

class LoadingLabel(QLabel):
    def __init__(self,parent=None):
        super().__init__("Loading",parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("color:palette(window-text);font-size:15px;padding:40px")
        self.step=0
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.advance)
    def showEvent(self,event):
        self.timer.start(320)
        super().showEvent(event)
    def hideEvent(self,event):
        self.timer.stop()
        super().hideEvent(event)
    def advance(self):
        self.step=(self.step+1)%4
        self.setText("Loading"+"."*self.step+" ")

class SshConnectDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect to Server")
        self.setMinimumWidth(480)
        layout=QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Connect to another systemd host. The account must allow systemctl access; "
            "privileged actions require passwordless sudo on the server."
        ))
        form=QFormLayout()
        self.host=QLineEdit(); self.host.setPlaceholderText("server.example.com")
        self.user=QLineEdit(getpass.getuser())
        self.port=QSpinBox(); self.port.setRange(1,65535); self.port.setValue(22)
        self.key=QLineEdit(); self.key.setPlaceholderText("Optional ~/.ssh/id_ed25519")
        self.password=QLineEdit(); self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Used once to establish SSH ControlMaster")
        form.addRow("Host:",self.host); form.addRow("User:",self.user)
        form.addRow("SSH port:",self.port); form.addRow("Private key:",self.key)
        form.addRow("Password:",self.password); layout.addLayout(form)
        buttons=QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def session(self):
        if not self.host.text().strip():
            raise ValueError("Enter an SSH host.")
        return RemoteSession(
            self.host.text().strip(),self.user.text().strip(),self.port.value(),
            os.path.expanduser(self.key.text().strip()),self.password.text(),
        )

def parse_unit_text(text):
    sections = {}
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            sections.setdefault(section, [])
            continue
        if section and "=" in line:
            key, value = line.split("=", 1)
            sections[section].append((key.strip(), value.strip()))
    return sections

def unit_value(sections, section, key, default=""):
    for candidate, value in reversed(sections.get(section, [])):
        if candidate == key:
            return value
    return default

def merge_unit_text(original, updates):
    lines = original.splitlines()
    existing_sections = set()
    positions = {}
    current = None
    for index, raw in enumerate(lines):
        match = re.fullmatch(r"\s*\[([^\]]+)\]\s*", raw)
        if match:
            current = match.group(1)
            existing_sections.add(current)
        elif current and "=" in raw:
            key = raw.split("=", 1)[0].strip()
            positions[(current, key)] = index

    for (section, key), value in updates.items():
        index = positions.get((section, key))
        replacement = f"{key}={value}"
        if index is not None:
            lines[index] = replacement
            continue
        if section not in existing_sections:
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend([f"[{section}]"])
            existing_sections.add(section)
        insertion = next((i for i in range(len(lines) - 1, -1, -1)
                          if lines[i].strip() == f"[{section}]"), -1)
        for i in range(insertion + 1, len(lines)):
            if lines[i].startswith("["):
                lines.insert(i, replacement)
                break
        else:
            lines.append(replacement)
    return "\n".join(lines).rstrip() + "\n"

def searchable_fields(task):
    startup = ""
    if task.kind in SYSTEMD_KINDS:
        startup = readable_unit_state(task.details.get("Unit file state", ""))
    elif task.enabled is not None:
        startup = "enabled" if task.enabled else "disabled"
    return {
        "name": task.name,
        "status": task.status,
        "state": task.status,
        "schedule": task.schedule,
        "trigger": task.schedule,
        "source": task.source,
        "user": task.user,
        "owner": task.user,
        "description": task.description,
        "command": task.command,
        "path": task.location,
        "startup": startup,
        "enabled": startup,
        "kind": task.kind,
    }

def matches_search(task, expression):
    tokens = re.findall(r'"[^"]*"|\(|\)|&&|\|\||!|(?:[A-Za-z_]+:)?[^\s()]+', expression)
    position = 0
    fields = searchable_fields(task)

    def atom():
        nonlocal position
        if position >= len(tokens):
            return True
        token = tokens[position]
        position += 1
        if token == "(":
            result = disjunction()
            if position < len(tokens) and tokens[position] == ")":
                position += 1
            return result
        if token in ("&&", "||"):
            return True
        negate = token == "!"
        if negate:
            return not atom()
        token = token.strip('"').lower()
        if ":" in token:
            key, value = token.split(":", 1)
            candidates = [fields.get(key, "")]
        else:
            value = token
            candidates = list(fields.values())
        return any(value in str(candidate).lower() for candidate in candidates)

    def conjunction():
        nonlocal position
        result = atom()
        while position < len(tokens) and tokens[position] not in (")", "||"):
            operator = tokens[position] if tokens[position] == "&&" else "and"
            if operator == "&&":
                position += 1
            result = atom() and result
        return result

    def disjunction():
        nonlocal position
        result = conjunction()
        while position < len(tokens) and tokens[position] == "||":
            position += 1
            right = conjunction()
            result = result or right
        return result

    return disjunction()

def discover(context=None):
    rows = []
    execute=context.run if context else run
    account=context.user if context else getpass.getuser()
    # System and user systemd services
    for user_scope in (False, True):
        ctl = ["systemctl", "--user"] if user_scope else ["systemctl"]
        out, _, _ = execute(ctl + ["list-unit-files", "--type=service", "--no-legend", "--no-pager"])
        for line in out.splitlines():
            p = line.split()
            if len(p) < 2 or not p[0].endswith(".service"):
                continue
            unit, state = p[0], p[1]
            active, _, _ = execute(ctl + ["is-active", unit])
            path = read_unit_value(ctl, unit, "FragmentPath", context)
            desc = read_unit_value(ctl, unit, "Description", context)
            execstart = read_unit_execstart(ctl, unit, context)
            owner = read_unit_value(ctl, unit, "User", context) if not user_scope else account
            owner = "" if owner in ("", "root", "system") else owner
            rows.append(Task(friendly_unit_name(unit), "User Systemd Services" if user_scope else "Systemd Services",
                readable_active_state(active), owner, desc, execstart,
                "On demand or via dependencies", path,
                "user-service" if user_scope else "service",
                state in ("enabled", "enabled-runtime", "static"),
                {"Unit": unit, "Unit file state": state, "Fragment": path}))
    # Timers (system + user)
    for user_scope in (False, True):
        ctl = ["systemctl", "--user"] if user_scope else ["systemctl"]
        out, _, _ = execute(ctl + ["list-timers", "--all", "--no-legend", "--no-pager"])
        for line in out.splitlines():
            p = line.split(None, 4)
            if not p or not p[-1].endswith(".timer"):
                continue
            unit = p[-1]
            active, _, _ = execute(ctl + ["is-active", unit])
            state, _, _ = execute(ctl + ["is-enabled", unit])
            path = read_unit_value(ctl, unit, "FragmentPath", context)
            desc = read_unit_value(ctl, unit, "Description", context)
            calendar = read_unit_value(ctl, unit, "TimersCalendar", context)
            schedule = f"Next {p[0]}" + (f" · Last {p[1]}" if len(p)>1 else "")
            owner = account if user_scope else read_unit_value(ctl, unit, "User", context)
            owner = "" if owner in ("", "root", "system") else owner
            rows.append(Task(friendly_unit_name(unit), "User Systemd Timers" if user_scope else "Systemd Timers",
                readable_active_state(active), owner, desc,
                read_unit_execstart(ctl, unit.removesuffix(".timer")+".service", context), schedule, path,
                "user-timer" if user_scope else "timer", state == "enabled",
                {"Unit": unit, "Unit file state": state, "Fragment": path, "OnCalendar": calendar}))
    # Crontabs: resolve executable, don't assume cron is installed or in PATH
    cron = shutil.which("crontab")
    if cron or context:
        out, _, rc = execute([cron or "crontab", "-l"])
        if rc == 0:
            lines=out.splitlines()
            for n, line in enumerate(lines, 1):
                s = line.strip()
                if not s or s.startswith("#") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", s):
                    continue
                p = s.split(None, 5)
                if len(p) >= 6:
                    sched, cmd = " ".join(p[:5]), p[5]
                else:
                    sched, cmd = s, ""
                custom_name=cron_name_for_lines(lines,n-1)
                rows.append(Task(custom_name or f"User crontab · line {n}", "User Crontab", "",
                    account, "Per-user cron entry", cmd, sched, "crontab -l",
                    "cron", True, {"Raw entry": s, "Line": n}))
    # System cron files
    if context:
        remote_cron_files=["/etc/crontab"]
        listed,_,_=execute(["find","/etc/cron.d","-maxdepth","1","-type","f"])
        remote_cron_files += [line for line in listed.splitlines() if line]
        for filename in remote_cron_files:
            text,_,rc=context.run(["cat",filename])
            if rc:
                continue
            lines=text.splitlines()
            for n,line in enumerate(lines,1):
                entry=line.strip()
                if not entry or entry.startswith("#") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=",entry):
                    continue
                parts=entry.split(None,6)
                if len(parts)<7:
                    continue
                custom_name=cron_name_for_lines(lines,n-1)
                rows.append(Task(
                    custom_name or f"{Path(filename).name} · line {n}","System Cron","",
                    parts[5],"System cron entry",parts[6]," ".join(parts[:5]),filename,
                    "system-cron",True,{"Raw entry":entry,"Line":n},
                ))
        for period in ("hourly","daily","weekly","monthly"):
            listed,_,_=execute(["find",f"/etc/cron.{period}","-maxdepth","1","-type","f"])
            for filename in listed.splitlines():
                if filename:
                    rows.append(Task(
                        Path(filename).name,"Periodic Cron","", "",f"Runs from cron.{period}",
                        filename,f"Every {period}",filename,"periodic",True,
                    ))
        return rows
    cronfiles = [Path("/etc/crontab")]
    if Path("/etc/cron.d").exists():
        cronfiles += list(Path("/etc/cron.d").glob("*"))
    for f in cronfiles:
        if not f.is_file():
            continue
        try:
            lines = f.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            s = line.strip()
            if not s or s.startswith("#") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", s):
                continue
            p = s.split(None, 6)
            if len(p) >= 7:
                sched, owner, cmd = " ".join(p[:5]), p[5], p[6]
            else:
                sched, owner, cmd = s, "root", ""
            custom_name=cron_name_for_lines(lines,n-1)
            rows.append(Task(custom_name or f"{f.name} · line {n}", "System Cron", "", owner,
                "System cron entry", cmd, sched, str(f), "system-cron", True, {"Raw entry": s, "Line": n}))
    for period in ("hourly", "daily", "weekly", "monthly"):
        d = Path("/etc") / f"cron.{period}"
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    rows.append(Task(f.name, "Periodic Cron", "", "",
                        f"Runs from cron.{period}", str(f), f" {period}", str(f),
                        "periodic", os.access(f, os.X_OK)))
    # Shell startup files and XDG autostart
    home = Path.home()
    paths = [home/".bashrc", home/".bash_profile", home/".profile", home/".zshrc",
             home/".zprofile", Path("/etc/profile"), Path("/etc/bash.bashrc"), Path("/etc/environment")]
    if Path("/etc/profile.d").exists():
        paths += list(Path("/etc/profile.d").glob("*.sh"))
    for f in paths:
        if f.exists():
            rows.append(Task(f.name, "Shell Startup", "",
                getpass.getuser() if str(f).startswith(str(home)) else "",
                "Shell initialization configuration", "", "Shell startup", str(f), "shell"))
    for d in (home/".config/autostart", Path("/etc/xdg/autostart")):
        if d.exists():
            for f in d.glob("*.desktop"):
                name, cmd = f.stem, ""
                try:
                    for ln in f.read_text(errors="replace").splitlines():
                        if ln.startswith("Name="): name = ln[5:]
                        if ln.startswith("Exec="): cmd = ln[5:]
                except OSError:
                    pass
                rows.append(Task(name, "Desktop Autostart", "",
                    getpass.getuser() if str(f).startswith(str(home)) else "",
                    "XDG desktop autostart", cmd, "Graphical login", str(f), "autostart"))
    return rows

class Worker(QObject):
    done = Signal(object, str)
    def __init__(self,context=None):
        super().__init__(); self.context=context
    def run(self):
        try:
            self.done.emit(discover(self.context), "")
        except Exception as e:
            try:
                self.done.emit([], str(e))
            except RuntimeError:
                pass

class TaskModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows = []
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)
    def columnCount(self, _parent=QModelIndex()):
        return len(COLS)
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid(): return None
        t = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            startup = ""
            if t.kind in SYSTEMD_KINDS:
                startup = readable_unit_state(t.details.get("Unit file state", ""))
            elif t.enabled is not None:
                startup = "Enabled" if t.enabled else "Disabled"
            return [t.name, t.status, t.schedule, startup, t.source, t.user][index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{t.name}\n{t.description}\n{t.location}"
    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLS[section]
    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

def privileged_write(path, data):
    helper = Path(__file__).with_name("privileged_writer.py")
    p = subprocess.run(["pkexec", sys.executable, str(helper), str(path)],
                       input=data, text=True, capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or "Authorization cancelled or write failed.")

def cron_expression(recurrence, minute, hour, weekday, monthday):
    if recurrence == "Every hour": return f"{minute} * * * *"
    if recurrence == "Daily": return f"{minute} {hour} * * *"
    if recurrence == "Weekdays": return f"{minute} {hour} * * 1-5"
    if recurrence == "Weekly": return f"{minute} {hour} * * {weekday}"
    if recurrence == "Monthly": return f"{minute} {hour} {monthday} * *"
    if recurrence == "Yearly": return f"{minute} {hour} {monthday} 1 *"
    return f"{minute} {hour} * * *"

def collapse_numbers(numbers):
    values = sorted(set(numbers))
    if not values:
        return ""
    ranges = []
    start = last = values[0]
    for value in values[1:]:
        if value == last + 1:
            last = value
            continue
        ranges.append(str(start) if start == last else f"{start}-{last}")
        start = last = value
    ranges.append(str(start) if start == last else f"{start}-{last}")
    return ",".join(ranges)

def parse_cron_field(value,minimum,maximum):
    values=set()
    for part in value.split(","):
        if part=="*":
            values.update(range(minimum,maximum+1))
            continue
        if "/" in part:
            part,step_text=part.split("/",1)
            step=int(step_text)
            if step<=0:
                raise ValueError("Invalid cron step")
        else:
            step=1
        if part=="*":
            start,end=minimum,maximum
        elif "-" in part:
            start_text,end_text=part.split("-",1)
            start,end=int(start_text),int(end_text)
        else:
            start=end=int(part)
        values.update(range(start,end+1,step))
    if not values or any(value<minimum or value>maximum for value in values):
        raise ValueError("Cron field outside supported range")
    return values

def calendar_expression(recurrence, date, time, weekday, monthday):
    d = date.toString("yyyy-MM-dd")
    hm = time.toString("HH:mm:ss")
    if recurrence == "Every hour": return f"*-*-* *:00:{time.toString('ss')}"
    if recurrence == "Daily": return f"*-*-* {hm}"
    if recurrence == "Weekdays": return f"Mon..Fri *-*-* {hm}"
    if recurrence == "Weekly": return f"{weekday} *-*-* {hm}"
    if recurrence == "Monthly": return f"*-*-{monthday:02d} {hm}"
    if recurrence == "Yearly": return f"*-{date.toString('MM')}-{date.toString('dd')} {hm}"
    return f"{d} {hm}"

class AdvancedSchedule(QDialog):
    def __init__(self, current, label, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Advanced schedule")
        self.resize(540, 180)
        l = QVBoxLayout(self)
        l.addWidget(QLabel(f"Manually edit the generated {label}:"))
        self.value = QLineEdit(current)
        l.addWidget(self.value)
        l.addWidget(QLabel("Cron uses five fields. systemd OnCalendar uses systemd calendar syntax."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); l.addWidget(bb)

class PermitHoursTable(QTableWidget):
    allToggled = Signal()
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.corner_check=QCheckBox()
        self.corner_check.setToolTip("Select or deselect every permitted hour")
        self.corner_check.setAutoFillBackground(True)
        self.setCornerWidget(self.corner_check)
        self.corner_check.toggled.connect(self.allToggled)
    def setAllSelected(self,selected):
        self.corner_check.blockSignals(True)
        self.corner_check.setChecked(selected)
        self.corner_check.blockSignals(False)

class CronHoursEditor(QWidget):
    changed = Signal()
    DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    MONTHS = ("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec")

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("Permitted run hours")
        intro.setStyleSheet("font-weight:600")
        outer.addWidget(intro)
        outer.addWidget(QLabel("Select the days and hours when this task may run."))
        month_row=QHBoxLayout()
        month_row.addWidget(QLabel("Months:"))
        self.month_checks={}
        for month in range(12):
            check=QCheckBox(self.MONTHS[month])
            check.setChecked(True)
            check.toggled.connect(self.update_preview)
            self.month_checks[month+1]=check
            month_row.addWidget(check)
        self.select_all_months=QPushButton("Select All")
        self.select_all_months.clicked.connect(self.toggle_all_months)
        month_row.addWidget(self.select_all_months)
        month_row.addStretch()
        outer.addLayout(month_row)
        self.grid = PermitHoursTable(7, 24)
        self.grid.setVerticalHeaderLabels(self.DAYS)
        self.grid.setHorizontalHeaderLabels([f"{hour:02d}" for hour in range(24)])
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().setMinimumSectionSize(20)
        self.grid.horizontalHeader().setDefaultSectionSize(25)
        self.grid.verticalHeader().setMinimumSectionSize(20)
        self.grid.verticalHeader().setDefaultSectionSize(24)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for column in range(24):
            self.grid.setColumnWidth(column,25)
        self.grid.viewport().installEventFilter(self)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setStyleSheet(
            "QTableWidget::item:checked{background:#3584e4;color:white}"
            "QTableWidget::item{padding:0;margin:0;border:0}"
        )
        for row in range(7):
            self.grid.setRowHeight(row, 23)
            for column in range(24):
                item = QTableWidgetItem()
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.grid.setItem(row, column, item)
        self.grid.itemChanged.connect(self.update_preview)
        self.grid.viewport().installEventFilter(self)
        self.grid.setMouseTracking(True)
        self.grid.cellPressed.connect(self.begin_drag_selection)
        self.grid.cellEntered.connect(self.continue_drag_selection)
        self.grid.horizontalHeader().sectionClicked.connect(self.toggle_hour)
        self.grid.verticalHeader().sectionClicked.connect(self.toggle_day)
        self.grid.allToggled.connect(self.toggle_all)
        self.dragging = False
        self.drag_state = Qt.CheckState.Checked
        self.grid.setMinimumHeight(7*23 + 28)
        outer.addWidget(self.grid, 0)
        self.toggle_hours_button=QPushButton("Deselect All")
        self.toggle_hours_button.clicked.connect(self.toggle_all)
        hours_toggle_row=QHBoxLayout()
        hours_toggle_row.addStretch()
        hours_toggle_row.addWidget(self.toggle_hours_button)
        outer.addLayout(hours_toggle_row)
        self.minute = QSpinBox()
        self.minute.setRange(0, 59)
        minute_row = QHBoxLayout()
        minute_row.addWidget(QLabel("Minute within selected hours:"))
        minute_row.addWidget(self.minute)
        minute_row.addStretch()
        outer.addLayout(minute_row)
        self.minute.valueChanged.connect(self.update_preview)
        self.preview = QLabel()
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview.setStyleSheet("padding:7px;background:palette(alternate-base);border:1px solid palette(mid)")
        outer.addWidget(QLabel("Generated cron schedule"))
        outer.addWidget(self.preview)
        self.advanced_value = ""
        self.advanced = QPushButton("Advanced schedule...")
        self.advanced.clicked.connect(self.open_advanced)
        outer.addWidget(self.advanced, 0, Qt.AlignmentFlag.AlignRight)
        self.set_selected([(day, hour) for day in range(5) for hour in range(8, 19)])

    def begin_drag_selection(self, row, column):
        item = self.grid.item(row, column)
        self.drag_state = (Qt.CheckState.Unchecked
                           if item.checkState() == Qt.CheckState.Checked
                           else Qt.CheckState.Checked)
        self.dragging = True
        item.setCheckState(self.drag_state)

    def continue_drag_selection(self, row, column):
        if self.dragging and QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            self.grid.item(row, column).setCheckState(self.drag_state)

    def eventFilter(self,obj,event):
        if obj is self.grid.viewport() and event.type()==QEvent.Type.MouseButtonRelease:
            self.dragging=False
        return super().eventFilter(obj,event)

    def mouseReleaseEvent(self, event):
        self.dragging = False
        super().mouseReleaseEvent(event)

    def toggle_hour(self, column):
        cells = [self.grid.item(day, column) for day in range(7)]
        state = (Qt.CheckState.Unchecked
                 if all(item.checkState() == Qt.CheckState.Checked for item in cells)
                 else Qt.CheckState.Checked)
        for item in cells:
            item.setCheckState(state)

    def toggle_day(self, row):
        cells = [self.grid.item(row, hour) for hour in range(24)]
        state = (Qt.CheckState.Unchecked
                 if all(item.checkState() == Qt.CheckState.Checked for item in cells)
                 else Qt.CheckState.Checked)
        for item in cells:
            item.setCheckState(state)

    def toggle_all(self,*_args):
        cells=[self.grid.item(day,hour) for day in range(7) for hour in range(24)]
        state=(Qt.CheckState.Unchecked
               if all(item.checkState()==Qt.CheckState.Checked for item in cells)
               else Qt.CheckState.Checked)
        self.grid.setAllSelected(state==Qt.CheckState.Checked)
        for item in cells:
            item.setCheckState(state)
        self.grid.update()

    def toggle_all_months(self):
        for check in self.month_checks.values():
            check.setChecked(True)

    def set_selected(self, cells):
        blocked = self.grid.blockSignals(True)
        selected = set(cells)
        for row in range(7):
            for column in range(24):
                state = Qt.CheckState.Checked if (row, column) in selected else Qt.CheckState.Unchecked
                self.grid.item(row, column).setCheckState(state)
        self.grid.blockSignals(blocked)
        self.update_preview()

    def anytime(self):
        self.set_selected([(day, hour) for day in range(7) for hour in range(24)])

    def business(self):
        self.set_selected([(day, hour) for day in range(5) for hour in range(8, 19)])

    def clear(self):
        self.set_selected([])

    def selected_by_days(self):
        hours_by_day = {}
        for day in range(7):
            hours = [hour for hour in range(24)
                     if self.grid.item(day, hour).checkState() == Qt.CheckState.Checked]
            if hours:
                hours_by_day[day] = hours
        return hours_by_day

    def load_schedule(self,schedule):
        try:
            expressions=[line.strip() for line in schedule.splitlines() if line.strip() and not line.lstrip().startswith("#")]
            if not expressions:
                return False
            selected=set()
            selected_months=set()
            minute_value=None
            for expression in expressions:
                fields=expression.split()
                if len(fields)!=5:
                    return False
                minute_text,hour_text,monthday_text,month_text,weekday_text=fields
                if monthday_text!="*" or any(c.isalpha() for c in expression):
                    return False
                minutes=parse_cron_field(minute_text,0,59)
                if len(minutes)!=1:
                    return False
                current_minute=next(iter(minutes))
                if minute_value is not None and minute_value!=current_minute:
                    return False
                minute_value=current_minute
                hours=parse_cron_field(hour_text,0,23)
                months=parse_cron_field(month_text,1,12)
                weekdays=parse_cron_field(weekday_text,0,7)
                selected_months.update(months)
                for cron_day in weekdays:
                    grid_day=(cron_day-1)%7
                    selected.update((grid_day,hour) for hour in hours)
            self.minute.setValue(minute_value)
            self.set_selected(selected)
            for month,check in self.month_checks.items():
                check.blockSignals(True)
                check.setChecked(month in selected_months)
                check.blockSignals(False)
            self.advanced_value=""
            self.update_preview()
            return True
        except (ValueError,IndexError):
            return False

    def generated(self):
        minute = self.minute.value()
        selected_months=[month for month,check in self.month_checks.items() if check.isChecked()]
        if not selected_months:
            return ""
        month_field=collapse_numbers(selected_months)
        grouped = {}
        for day, hours in self.selected_by_days().items():
            grouped.setdefault(tuple(hours), []).append((day + 1) % 7)
        return "\n".join(
            f"{minute} {collapse_numbers(hours)} * {month_field or '*'} {collapse_numbers(days)}"
            for hours, days in grouped.items()
        )

    def value(self):
        return self.advanced_value or self.generated()

    def update_preview(self, *_args):
        if self.advanced_value and _args:
            self.advanced_value = ""
        if hasattr(self,"grid"):
            cells=[self.grid.item(day,hour) for day in range(7) for hour in range(24)]
            self.grid.setAllSelected(bool(cells) and all(item.checkState()==Qt.CheckState.Checked for item in cells))
            if hasattr(self,"toggle_hours_button"):
                self.toggle_hours_button.setText(
                    "Deselect All" if self.grid.corner_check.isChecked() else "Select All"
                )
        self.preview.setText(self.value() or "No permitted hours selected.")
        self.changed.emit()

    def open_advanced(self):
        dialog = AdvancedSchedule(self.value(), "cron schedule (one five-field expression per line)", self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.advanced_value = dialog.value.text().strip()
            self.update_preview()

class ScheduleEditor(QWidget):
    changed = Signal()
    def __init__(self, mode="cron", parent=None):
        super().__init__(parent)
        self.mode = mode
        self.advanced_value = ""
        outer = QVBoxLayout(self); outer.setContentsMargins(0,0,0,0)
        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(True)
        self.calendar.setSelectedDate(QDate.currentDate())
        outer.addWidget(QLabel("Calendar"))
        outer.addWidget(self.calendar)
        row = QHBoxLayout()
        self.recurrence = QComboBox()
        self.recurrence.addItems(["Every hour", "Daily", "Weekdays", "Weekly", "Monthly", "Yearly"])
        self.time = QTimeEdit(); self.time.setDisplayFormat("HH:mm:ss"); self.time.setTime(self.time.time().fromString("09:00:00","HH:mm:ss"))
        row.addWidget(QLabel("Repeat:")); row.addWidget(self.recurrence, 2)
        row.addWidget(QLabel("Time:")); row.addWidget(self.time, 1)
        outer.addLayout(row)
        row2 = QHBoxLayout()
        self.weekday = QComboBox()
        self.weekday.addItems(["Mon","Tue","Wed","Thu","Fri","Sat","Sun"])
        self.monthday = QSpinBox(); self.monthday.setRange(1,31); self.monthday.setValue(1)
        row2.addWidget(QLabel("Day of week:")); row2.addWidget(self.weekday)
        row2.addWidget(QLabel("Day of month:")); row2.addWidget(self.monthday)
        outer.addLayout(row2)
        self.preview = QLabel(); self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview.setStyleSheet("padding:7px;background:palette(alternate-base);border:1px solid palette(mid)")
        outer.addWidget(QLabel("Generated schedule")); outer.addWidget(self.preview)
        advrow = QHBoxLayout(); advrow.addStretch()
        self.advanced = QPushButton("Advanced...")
        advrow.addWidget(self.advanced); outer.addLayout(advrow)
        for w in (self.calendar, self.recurrence, self.time, self.weekday, self.monthday):
            if hasattr(w, "selectionChanged"): w.selectionChanged.connect(self.update_preview)
            elif hasattr(w, "currentIndexChanged"): w.currentIndexChanged.connect(self.update_preview)
            elif hasattr(w, "timeChanged"): w.timeChanged.connect(self.update_preview)
            elif hasattr(w, "valueChanged"): w.valueChanged.connect(self.update_preview)
        self.advanced.clicked.connect(self.open_advanced)
        self.update_preview()
    def generated(self):
        if self.mode == "cron":
            return cron_expression(self.recurrence.currentText(), self.time.time().minute(),
                self.time.time().hour(), self.weekday.currentIndex(), self.monthday.value())
        return calendar_expression(self.recurrence.currentText(), self.calendar.selectedDate(),
            self.time.time(), self.weekday.currentText(), self.monthday.value())
    def value(self):
        return self.advanced_value or self.generated()
    def update_preview(self, *_args):
        self.preview.setText(self.value())
        self.changed.emit()
    def open_advanced(self):
        label = "cron expression" if self.mode == "cron" else "OnCalendar expression"
        d = AdvancedSchedule(self.value(), label, self)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.advanced_value = d.value.text().strip()
            self.update_preview()

class TaskWizard(QWizard):
    def __init__(self, parent=None, edit_task=None):
        super().__init__(parent)
        self.setWindowTitle("Create Task" if edit_task is None else "Edit Task")
        self.setMinimumSize(860, 820)
        self.edit_task = edit_task
        self.kind = "user-cron"
        self._build_type_page()
        self._build_config_page()
        self._build_review_page()
        self.currentIdChanged.connect(self.page_changed)
        if edit_task:
            self.setWindowTitle("Edit Task — " + edit_task.name)
            self._select_existing(edit_task)
            self.setStartId(1)
            QTimer.singleShot(0, lambda: self.setCurrentId(1))
    def closeEvent(self,event):
        super().closeEvent(event)
    def _build_type_page(self):
        page = QWizardPage(); page.setTitle("Create Task")
        page.setSubTitle("Choose the type of task you want to create.")
        v = QVBoxLayout(page)
        self.type_group = QButtonGroup(self)
        self.radios = {}
        groups = [
            ("Crontab", [("User","user-cron"),("System","system-cron"),("Periodic","periodic")]),
            ("Systemd", [("System Service","system-service"),("User Service","user-service"),
                         ("System Timer","system-timer"),("User Timer","user-timer")]),
        ]
        for title, choices in groups:
            box = QGroupBox(title); h = QHBoxLayout(box)
            for label, key in choices:
                rb = QRadioButton(label); self.type_group.addButton(rb); self.radios[key] = rb
                rb.toggled.connect(lambda checked, k=key: self.select_kind(k) if checked else None)
                h.addWidget(rb)
            h.addStretch(); v.addWidget(box)
        self.radios["user-cron"].setChecked(True)
        v.addStretch()
        self.addPage(page)
    def _build_config_page(self):
        self.config_page = QWizardPage(); self.config_page.setTitle("Configure Task")
        self.config_page.setSubTitle("Configure the task using the controls for the selected scheduler.")
        self.config_layout = QVBoxLayout(self.config_page)
        self.config_layout.setContentsMargins(0, 0, 0, 0)
        self.addPage(self.config_page)
        self.rebuild_config()
    def _field_form(self):
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.command_edit = QLineEdit()
        self.description_edit = QLineEdit()
        self.run_user = QLineEdit(getpass.getuser())
        form.addRow("Task name:", self.name_edit)
        form.addRow("Command / executable:", self.command_edit)
        form.addRow("Description:", self.description_edit)
        if self.kind in ("system-cron","periodic","system-service","system-timer"):
            form.addRow("Run as user:", self.run_user)
        return form

    def _service_form(self):
        self.service_fields = {}
        tabs = QTabWidget()
        definitions = [
            ("Unit", [
                ("Documentation", "Unit", "Documentation", QLineEdit, ""),
                ("After", "Unit", "After", QComboBox, "network.target"),
                ("Wants", "Unit", "Wants", QComboBox, ""),
                ("Requires", "Unit", "Requires", QComboBox, ""),
                ("Condition path exists", "Unit", "ConditionPathExists", QLineEdit, ""),
                ("Condition kernel command line", "Unit", "ConditionKernelCommandLine", QLineEdit, ""),
                ("Start limit interval", "Unit", "StartLimitIntervalSec", QLineEdit, ""),
                ("Start limit burst", "Unit", "StartLimitBurst", QSpinBox, -1),
            ]),
            ("Process", [
                ("Service type", "Service", "Type", QComboBox, "simple"),
                ("Before start", "Service", "ExecStartPre", QLineEdit, ""),
                ("After start", "Service", "ExecStartPost", QLineEdit, ""),
                ("Stop command", "Service", "ExecStop", QLineEdit, ""),
                ("Reload command", "Service", "ExecReload", QLineEdit, ""),
                ("Working directory", "Service", "WorkingDirectory", QLineEdit, ""),
                ("Environment", "Service", "Environment", QPlainTextEdit, ""),
                ("Environment file", "Service", "EnvironmentFile", QLineEdit, ""),
                ("Restart policy", "Service", "Restart", QComboBox, "no"),
                ("Restart delay", "Service", "RestartSec", QLineEdit, "100ms"),
                ("Start timeout", "Service", "TimeoutStartSec", QLineEdit, "90s"),
                ("Stop timeout", "Service", "TimeoutStopSec", QLineEdit, "90s"),
                ("State directory", "Service", "StateDirectory", QLineEdit, ""),
                ("Logs directory", "Service", "LogsDirectory", QLineEdit, ""),
                ("Runtime directory", "Service", "RuntimeDirectory", QLineEdit, ""),
                ("Runtime directory preserve", "Service", "RuntimeDirectoryPreserve", QComboBox, "no"),
                ("PID file", "Service", "PIDFile", QLineEdit, ""),
                ("Kill signal", "Service", "KillSignal", QComboBox, "SIGTERM"),
                ("Send SIGKILL", "Service", "SendSIGKILL", QComboBox, "yes"),
                ("Kill mode", "Service", "KillMode", QComboBox, "control-group"),
                ("Success exit status", "Service", "SuccessExitStatus", QLineEdit, ""),
                ("Standard output", "Service", "StandardOutput", QComboBox, "journal"),
                ("Standard error", "Service", "StandardError", QComboBox, "inherit"),
                ("Syslog identifier", "Service", "SyslogIdentifier", QLineEdit, ""),
            ]),
            ("Security", [
                ("User", "Service", "User", QLineEdit, "root"),
                ("Group", "Service", "Group", QLineEdit, ""),
                ("Nice level", "Service", "Nice", QSpinBox, 0),
                ("UMask", "Service", "UMask", QLineEdit, "0022"),
                ("Max open files", "Service", "LimitNOFILE", QLineEdit, ""),
                ("Private temporary files", "Service", "PrivateTmp", QComboBox, "false"),
                ("Protect system", "Service", "ProtectSystem", QComboBox, "no"),
                ("Protect home", "Service", "ProtectHome", QComboBox, "no"),
                ("No new privileges", "Service", "NoNewPrivileges", QComboBox, "false"),
            ]),
            ("Install", [
                ("Install target", "Install", "WantedBy", QComboBox, "multi-user.target"),
                ("Required by", "Install", "RequiredBy", QLineEdit, ""),
                ("Alias", "Install", "Alias", QLineEdit, ""),
            ]),
        ]
        for title, fields in definitions:
            page = QWidget()
            form = QFormLayout(page)
            for label, section, key, widget_type, default in fields:
                if self.edit_task:
                    default = ""
                if widget_type is QComboBox:
                    widget = QComboBox()
                    options = {
                        "RuntimeDirectoryPreserve": ["no","yes","restart"],
                        "KillSignal": ["SIGTERM","SIGINT","SIGQUIT","SIGHUP","SIGKILL","SIGUSR1","SIGUSR2"],
                        "SendSIGKILL": ["yes","no"],
                        "After": ["", "network.target", "network-online.target", "local-fs.target",
                                  "remote-fs.target", "multi-user.target", "graphical.target"],
                        "Wants": ["", "network.target", "network-online.target", "local-fs.target",
                                  "remote-fs.target", "graphical-session.target"],
                        "Requires": ["", "network-online.target", "local-fs.target",
                                     "remote-fs.target", "multi-user.target"],
                        "Type": ["simple", "exec", "forking", "oneshot", "notify", "idle", "dbus"],
                        "Restart": ["no", "always", "on-success", "on-failure", "on-abnormal", "on-abort", "on-watchdog"],
                        "KillMode": ["control-group", "mixed", "process", "none"],
                        "StandardOutput": ["journal", "journal-or-kmsg", "inherit", "null", "tty"],
                        "StandardError": ["inherit", "journal", "journal-or-kmsg", "null", "tty"],
                        "PrivateTmp": ["false", "true", "yes", "no", "disconnected"],
                        "ProtectSystem": ["no", "yes", "full", "strict"],
                        "ProtectHome": ["no", "yes", "read-only", "tmpfs"],
                        "NoNewPrivileges": ["false", "true"],
                        "WantedBy": ["multi-user.target", "graphical.target", "default.target",
                                     "timers.target"],
                    }[key]
                    if self.edit_task:
                        widget.addItem("")
                    widget.addItems(options)
                    widget.setEditable(key in ("After","Wants","Requires","WantedBy"))
                    widget.setCurrentText(str(default))
                    option_help = {
                        "Type": {
                            "simple": "Starts the configured process and considers it running immediately.",
                            "exec": "Like simple, but waits until ExecStart has successfully executed.",
                            "forking": "For daemons that fork once and then exit the parent process.",
                            "oneshot": "Runs the command once and becomes inactive after success.",
                            "notify": "Waits for the program to signal readiness through sd_notify.",
                            "idle": "Delays execution until other startup jobs finish.",
                            "dbus": "Waits for the program to acquire its configured D-Bus name.",
                        },
                        "Restart": {
                            "no": "Never restart automatically.",
                            "always": "Restart after every exit, success or failure.",
                            "on-success": "Restart only after a successful exit.",
                            "on-failure": "Restart after failures, signals, or timeouts.",
                            "on-abnormal": "Restart after a signal, timeout, or watchdog failure, but not normal failures.",
                            "on-abort": "Restart only after a process signal or timeout.",
                            "on-watchdog": "Restart only when the watchdog reports failure.",
                        },
                        "KillMode": {
                            "control-group": "Stop the main process and all remaining child processes.",
                            "mixed": "SIGTERM the whole group, then SIGKILL only the main process if needed.",
                            "process": "Stop only the main process; children may survive.",
                            "none": "Do not send a stop signal to any process.",
                        },
                    }.get(key,{})
                    for index, option in enumerate(options, start=1 if self.edit_task else 0):
                        widget.setItemData(index, option_help.get(option, ""), Qt.ItemDataRole.ToolTipRole)
                    if key == "Type":
                        widget.setToolTip(
                            "simple: starts immediately; oneshot: one command then exits; "
                            "forking: daemonizes; notify: reports readiness; exec: waits for exec."
                        )
                else:
                    widget = widget_type()
                    if isinstance(widget, QLineEdit):
                        widget.setText(str(default))
                    elif isinstance(widget, QPlainTextEdit):
                        widget.setPlainText(str(default))
                        widget.setMaximumHeight(90)
                    elif isinstance(widget, QSpinBox):
                        widget.setRange(-1, 100)
                        widget.setValue(int(default or 0))
                help_button = QToolButton()
                help_button.setText("?")
                help_button.setFixedSize(22, 22)
                help_text = FIELD_HELP.get((section, key), f"Controls systemd's {key} setting.")
                help_button.setToolTip(help_text)
                help_button.clicked.connect(
                    lambda _checked=False, title=label, text=help_text:
                    QMessageBox.information(self, title, text)
                )
                form.addRow(label + ":", self._field_with_help(widget, help_button))
                self.service_fields[(section, key)] = widget
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            tabs.addTab(scroll, title)
        if self.edit_task:
            try:
                context=getattr(self.parent(),"remote",None)
                source_path=Path(self.edit_task.location)
                if self.edit_task.kind in ("timer","user-timer"):
                    source_path=source_path.with_name(source_path.name.removesuffix(".timer")+".service")
                source_text=context.read_text(str(source_path)) if context else source_path.read_text(errors="replace")
            except (OSError,RuntimeError):
                source_text=""
            known={
                ("Unit","Documentation"),("Unit","After"),("Unit","Wants"),("Unit","Requires"),
                ("Unit","ConditionPathExists"),("Unit","ConditionKernelCommandLine"),
                ("Unit","StartLimitIntervalSec"),("Unit","StartLimitBurst"),("Unit","Description"),
                ("Service","Type"),("Service","ExecStart"),("Service","ExecStartPre"),
                ("Service","ExecStartPost"),("Service","ExecStop"),("Service","ExecReload"),
                ("Service","WorkingDirectory"),("Service","Environment"),("Service","EnvironmentFile"),
                ("Service","Restart"),("Service","RestartSec"),("Service","TimeoutStartSec"),
                ("Service","TimeoutStopSec"),("Service","StateDirectory"),("Service","LogsDirectory"),
                ("Service","RuntimeDirectory"),("Service","RuntimeDirectoryPreserve"),
                ("Service","PIDFile"),("Service","KillSignal"),("Service","SendSIGKILL"),
                ("Service","KillMode"),("Service","SuccessExitStatus"),("Service","StandardOutput"),
                ("Service","StandardError"),("Service","SyslogIdentifier"),("Service","User"),
                ("Service","Group"),("Service","Nice"),("Service","UMask"),("Service","LimitNOFILE"),
                ("Service","PrivateTmp"),("Service","ProtectSystem"),("Service","ProtectHome"),
                ("Service","NoNewPrivileges"),
                ("Install","WantedBy"),("Install","RequiredBy"),("Install","Alias"),
            }
            additional=[]
            section=None
            additional_section=None
            for raw in source_text.splitlines():
                line=raw.strip()
                if line.startswith("[") and line.endswith("]"):
                    section=line[1:-1]
                    continue
                if raw.strip().startswith("#"):
                    additional.append(raw)
                    continue
                if "=" not in line:
                    continue
                key=line.split("=",1)[0].strip()
                if (section,key) not in known:
                    if additional_section!=section:
                        if additional and additional[-1].strip():
                            additional.append("")
                        additional.append(f"[{section}]")
                        additional_section=section
                    additional.append(raw)
            additional_text="\n".join(additional)
            self.additional_directives=QPlainTextEdit()
            self.additional_directives.setPlainText(additional_text)
            self.additional_directives.setPlaceholderText("Imported unrecognized directives, one key=value per line")
            additional_page=QWidget(); additional_layout=QVBoxLayout(additional_page)
            additional_layout.addWidget(QLabel("Additional directives not exposed in the standard tabs"))
            additional_layout.addWidget(self.additional_directives)
            tabs.addTab(additional_page,"Additional")
        return tabs

    @staticmethod
    def _field_with_help(widget, help_button):
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(widget, 1)
        layout.addWidget(help_button)
        return container
    def select_kind(self, kind):
        if kind == self.kind and hasattr(self, "name_edit"): return
        self.kind = kind
        if hasattr(self, "config_layout"):
            self.rebuild_config()
    def rebuild_config(self):
        self._clear_layout(self.config_layout)
        self.name_edit = self.command_edit = self.description_edit = self.run_user = None
        self.service_fields = {}
        if self.kind not in ("system-service", "user-service", "system-timer", "user-timer"):
            self.config_layout.addLayout(self._field_form())
        self.schedule_editor = None
        self.period_combo = None
        if self.kind in ("user-cron","system-cron"):
            self.schedule_editor = CronHoursEditor()
            self.config_layout.addWidget(self.schedule_editor, 1)
        elif self.kind in ("system-timer","user-timer"):
            self.schedule_editor = ScheduleEditor("calendar")
            self.config_layout.addWidget(self.schedule_editor, 1)
        elif self.kind == "periodic":
            row = QHBoxLayout(); row.addWidget(QLabel("Run frequency:"))
            self.period_combo = QComboBox(); self.period_combo.addItems(["hourly","daily","weekly","monthly"])
            row.addWidget(self.period_combo); row.addStretch(); self.config_layout.addLayout(row)
            self.config_layout.addWidget(QLabel("The command is installed as an executable in /etc/cron.{hourly,daily,weekly,monthly}."))
        if self.kind in ("system-service", "user-service", "system-timer", "user-timer"):
            self.config_layout.addLayout(self._basic_service_form())
            preset_row = QHBoxLayout()
            preset_row.addWidget(QLabel("<b>Service preset:</b>"))
            self.service_preset = QComboBox()
            self.service_preset.addItems(SERVICE_PRESETS)
            self.service_preset.currentTextChanged.connect(self.apply_service_preset)
            self.service_preset.setToolTip("Choose a common starting point. Every value remains editable.")
            preset_row.addWidget(self.service_preset, 1)
            self.config_layout.addLayout(preset_row)
            self.config_layout.addWidget(self._service_form(), 2)
            if self.kind.startswith("user-"):
                self.service_fields[("Service", "User")].setEnabled(False)
        self.enabled_check = QCheckBox("Enable after creation"); self.enabled_check.setChecked(True)
        self.persistent_check = QCheckBox("Persistent — run missed timer after downtime"); self.persistent_check.setChecked(True)
        if self.kind in ("system-timer","user-timer"):
            self.config_layout.addWidget(self.persistent_check)
        self.config_layout.addWidget(self.enabled_check)
        self.config_layout.addStretch()
        self._restore_edit_values()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)
                child_layout.deleteLater()

    def apply_service_preset(self, preset):
        if not hasattr(self, "service_fields"):
            return
        for (section, key), value in SERVICE_PRESETS.get(preset, {}).items():
            widget = self.service_fields.get((section, key))
            if isinstance(widget, QComboBox):
                widget.setCurrentText(value)
            elif widget is not None:
                widget.setText(value)

    def _basic_service_form(self):
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.command_edit = QLineEdit()
        self.description_edit = QLineEdit()
        self.run_user = QLineEdit(getpass.getuser())
        self.unit_write_mode = QComboBox()
        self.unit_write_mode.addItem("Edit core unit file","core")
        self.unit_write_mode.addItem("Create/edit drop-in override","override")
        self.unit_write_mode.setToolTip(
            "Override: preserves the package/vendor unit and writes only changed settings "
            "under unit.d/override.conf. Core: edits the actual discovered unit file."
        )
        form.addRow("Unit name:", self.name_edit)
        form.addRow("Executable / command:", self.command_edit)
        form.addRow("Description:", self.description_edit)
        if self.edit_task:
            form.addRow("Write target:", self.unit_write_mode)
        return form
    def _restore_edit_values(self):
        t = self.edit_task
        if not t: return
        self.name_edit.setText(t.details.get("Unit", t.name).removesuffix(".service").removesuffix(".timer"))
        self.description_edit.setText(t.description)
        if self.run_user and t.user: self.run_user.setText(t.user)
        if self.schedule_editor and t.schedule:
            if t.kind in ("cron","system-cron") and hasattr(self.schedule_editor,"load_schedule"):
                if not self.schedule_editor.load_schedule(t.schedule):
                    self.schedule_editor.advanced_value=t.schedule
                    self.schedule_editor.update_preview()
            else:
                self.schedule_editor.advanced_value = (t.details.get("OnCalendar", "") if t.kind in ("timer","user-timer") else t.schedule)
                self.schedule_editor.update_preview()
        if hasattr(self, "service_fields"):
            source = Path(t.location)
            if t.kind in ("timer", "user-timer"):
                source = source.with_name(source.name.removesuffix(".timer") + ".service")
            try:
                context=getattr(self.parent(), "remote", None)
                text=context.read_text(str(source)) if context else source.read_text(errors="replace")
            except (OSError,RuntimeError):
                text = ""
            sections = parse_unit_text(text)
            self.source_keys=set()
            self.additional_directives=QPlainTextEdit() if not hasattr(self,"additional_directives") else self.additional_directives
            for section,entries in sections.items():
                for key,value in entries:
                    self.source_keys.add((section,key))
            source_exec=unit_value(sections,"Service","ExecStart")
            self.command_edit.setText(source_exec if source_exec and not source_exec.startswith("{") else t.command)
            for (section, key), widget in self.service_fields.items():
                if key == "Environment":
                    value = "\n".join(value for candidate, value in sections.get(section, [])
                                      if candidate == key)
                else:
                    value = unit_value(sections, section, key)
                if not value:
                    if (section, key) in (("Unit", "Description"), ("Service", "ExecStart")):
                        value = t.description if key == "Description" else t.command
                    else:
                        continue
                if isinstance(widget, QComboBox):
                    widget.setCurrentText(value)
                elif isinstance(widget, QSpinBox):
                    try: widget.setValue(int(value))
                    except ValueError: pass
                elif isinstance(widget, QPlainTextEdit):
                    widget.setPlainText(value)
                else:
                    widget.setText(value)
    def _select_existing(self, task):
        mapping = {"cron":"user-cron","system-cron":"system-cron","periodic":"periodic",
                   "service":"system-service","timer":"system-timer",
                   "user-service":"user-service","user-timer":"user-timer"}
        kind = mapping.get(task.kind, "user-cron")
        self.kind = kind
        self.radios[kind].setChecked(True)
        self.rebuild_config()
    def page_changed(self, page_id):
        if page_id == 2:
            if not getattr(self,"review_edited",False):
                self.preview.blockSignals(True)
                self.preview.setPlainText(self.generate_preview())
                self.preview.blockSignals(False)
    def generate_preview(self):
        d = self.values()
        k = self.kind
        if k in ("user-cron","system-cron"):
            owner = f"{d['user']} " if k == "system-cron" else ""
            entries = "\n".join(f"{line} {owner}{d['command']}"
                                for line in d["schedule"].splitlines() if line.strip())
            return f"# Linux Task Scheduler: {d['name']}\n{entries}\n"
        if k == "periodic":
            return f"Path: /etc/cron.{d['period']}/{d['name']}\n#!/bin/sh\n{d['command']}\n"
        s = build_service_text(d)
        if k in ("system-timer","user-timer"):
            s += "\n--- timer ---\n" + build_timer_text(d)
        return s
    def _build_review_page(self):
        page = QWizardPage(); page.setTitle("Review")
        page.setSubTitle("Review and edit the final configuration before saving.")
        v = QVBoxLayout(page)
        self.preview = QPlainTextEdit()
        self.preview.setPlaceholderText("Generated configuration")
        self.preview.textChanged.connect(self._review_text_changed)
        v.addWidget(self.preview,1)
        tools=QHBoxLayout()
        tools.addStretch()
        self.restore_preview=QPushButton("Regenerate from controls")
        self.restore_preview.clicked.connect(self._regenerate_review)
        tools.addWidget(self.restore_preview)
        v.addLayout(tools)
        self.review_edited=False
        self.addPage(page)

    def _review_text_changed(self):
        if hasattr(self,"preview"):
            self.review_edited=True

    def _regenerate_review(self):
        self.preview.blockSignals(True)
        self.preview.setPlainText(self.generate_preview())
        self.preview.blockSignals(False)
        self.review_edited=True
    def values(self):
        schedule = self.schedule_editor.value() if self.schedule_editor else ""
        command = self.command_edit.text().strip()
        service = {}
        if hasattr(self, "service_fields"):
            for (section, key), widget in self.service_fields.items():
                if isinstance(widget, QComboBox): value = widget.currentText()
                elif isinstance(widget, QPlainTextEdit): value = widget.toPlainText().strip().replace("\n", "\n")
                elif isinstance(widget, QSpinBox): value = str(widget.value())
                else: value = widget.text().strip()
                if value=="-1":
                    value=""
                if self.edit_task and hasattr(self,"source_keys") and (section,key) not in self.source_keys:
                    if value in ("","0","no","false","inherit","journal","simple","control-group","100ms","90s","0022","root","SIGTERM","yes","network.target","timers.target","multi-user.target"):
                        continue
                service[(section, key)] = value
            service[("Service", "ExecStart")] = command or service.get(("Service", "ExecStart"), "")
            service[("Unit", "Description")] = self.description_edit.text().strip() or self.name_edit.text().strip()
        return {"kind":self.kind,"name":self.name_edit.text().strip(),"command":command,
                "description":self.description_edit.text().strip(),
                "user":service.get(("Service","User"), self.run_user.text().strip() if self.run_user else ""),
                "schedule":schedule,"period":self.period_combo.currentText() if self.period_combo else "daily",
                "enabled":self.enabled_check.isChecked(),"persistent":self.persistent_check.isChecked(),
                "service":service,
                "additional_directives":self.additional_directives.toPlainText().strip() if hasattr(self,"additional_directives") else "",
                "unit_write_mode":self.unit_write_mode.currentData() if hasattr(self,"unit_write_mode") else "core",
                "edit_task":bool(self.edit_task),
                "source_keys":getattr(self,"source_keys",set())}
    def validateCurrentPage(self):
        if self.currentId() == 2 and getattr(self,"review_edited",False):
            text=self.preview.toPlainText().strip()
            if not text:
                QMessageBox.warning(self,"Empty configuration","Enter a configuration or choose Regenerate from controls."); return False
            if self.kind in ("system-service","user-service","system-timer","user-timer"):
                sections=parse_unit_text(text)
                required="Timer" if self.kind in ("system-timer","user-timer") else "Service"
                if required not in sections:
                    QMessageBox.warning(self,"Invalid configuration",f"The review must contain a [{required}] section."); return False
            elif self.kind in ("user-cron","system-cron","periodic"):
                if self.kind in ("user-cron","system-cron"):
                    for line in text.splitlines():
                        line=line.strip()
                        if not line or line.startswith("#"):
                            continue
                        fields=line.split(None,5 if self.kind=="user-cron" else 6)
                        minimum=6 if self.kind=="user-cron" else 7
                        if len(fields)<minimum:
                            QMessageBox.warning(self,"Invalid crontab","Each active line must contain a valid schedule and command."); return False
        if self.currentId() == 1:
            d = self.values()
            if not d["name"]:
                QMessageBox.warning(self,"Missing task name","Enter a task name."); return False
            if not d["command"] and not d["service"].get(("Service","ExecStart")):
                QMessageBox.warning(self,"Missing command","Enter a command or executable."); return False
            if self.kind in ("user-cron","system-cron"):
                lines = [line for line in d["schedule"].splitlines() if line.strip()]
                if not lines or any(len(line.split()) != 5 for line in lines):
                    QMessageBox.warning(self,"Invalid cron expression","Select at least one permitted hour."); return False
            if self.kind in ("system-timer","user-timer") and not d["schedule"]:
                QMessageBox.warning(self,"Missing schedule","Choose a timer schedule."); return False
        return True
    def accept(self):
        try:
            d = self.values()
            d["review_text"] = self.preview.toPlainText() if hasattr(self,"preview") else ""
            d["review_edited"] = getattr(self,"review_edited",False)
            if self.edit_task and d["kind"] in ("system-service","user-service","system-timer","user-timer"):
                mode=d.get("unit_write_mode","core")
                if mode=="core":
                    answer=QMessageBox.warning(
                        self,"Edit Core Unit File",
                        "Core mode edits the actual discovered unit file. Vendor/package files may be overwritten. Continue?",
                        QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if answer != QMessageBox.StandardButton.Yes:
                        return
                else:
                    answer=QMessageBox.information(
                        self,"Drop-in Override",
                        "Override mode will write changes to a systemd drop-in override without replacing the vendor unit.",
                        QMessageBox.StandardButton.Ok,
                    )
            context=getattr(self.parent(), "remote", None)
            if self.edit_task: update_task(self.edit_task, d, context)
            else: create_task(d, context)
        except Exception as e:
            QMessageBox.critical(self,"Task operation failed",str(e)); return
        super().accept()

def build_service_text(d):
    if d.get("service"):
        service_values = d["service"]
        sections = {}
        baseline_defaults={
            ("Unit","After"): "network.target",
            ("Unit","StartLimitBurst"): "0",
            ("Service","Restart"): "no",
            ("Service","RestartSec"): "100ms",
            ("Service","TimeoutStartSec"): "90s",
            ("Service","TimeoutStopSec"): "90s",
            ("Service","RuntimeDirectoryPreserve"): "no",
            ("Service","KillSignal"): "SIGTERM",
            ("Service","SendSIGKILL"): "yes",
            ("Service","KillMode"): "control-group",
            ("Service","StandardOutput"): "journal",
            ("Service","StandardError"): "inherit",
            ("Service","User"): "root",
            ("Service","Nice"): "0",
            ("Service","UMask"): "0022",
            ("Service","PrivateTmp"): "false",
            ("Service","ProtectSystem"): "no",
            ("Service","ProtectHome"): "no",
            ("Service","NoNewPrivileges"): "false",
        }
        for (section, key), value in service_values.items():
            identity=(section,key)
            if not d.get("edit_task") and identity in baseline_defaults and value==baseline_defaults[identity]:
                continue
            if d.get("edit_task") and identity not in d.get("source_keys",set()) and identity in baseline_defaults and value==baseline_defaults[identity]:
                continue
            if section == "Service" and key == "Environment":
                values = [line.strip() for line in value.splitlines() if line.strip()]
                for item in values:
                    sections.setdefault(section, []).append((key, item))
            elif value != "":
                sections.setdefault(section, []).append((key, value))
        section=None
        for raw in d.get("additional_directives","").splitlines():
            line=raw.strip()
            if line.startswith("[") and line.endswith("]"):
                section=line[1:-1]
            elif section and "=" in line:
                key,value=line.split("=",1)
                sections.setdefault(section,[]).append((key.strip(),value.strip()))
        sections.setdefault("Unit", []).append(("Description", d["description"] or d["name"]))
        sections.setdefault("Service", []).append(("ExecStart", d["command"]))
        lines = []
        for section in ("Unit", "Service", "Install"):
            entries = sections.get(section)
            if not entries:
                continue
            if lines:
                lines.append("")
            lines.append(f"[{section}]")
            seen = set()
            for key, value in entries:
                if key != "Environment" and key in seen:
                    continue
                seen.add(key)
                lines.append(f"{key}={value}")
        return "\n".join(lines).rstrip() + "\n"
    text = f"[Unit]\nDescription={d['description'] or d['name']}\n\n"
    text += "[Service]\n"
    if d["kind"] in ("system-service","user-service","system-timer","user-timer"):
        text += "Type=simple\n"
    text += f"ExecStart={d['command']}\n"
    if not d["kind"].startswith("user-"):
        text += f"User={d['user'] or 'root'}\n"
    return text

def build_timer_text(d):
    name = d["name"].removesuffix(".service").removesuffix(".timer")
    return (f"[Unit]\nDescription=Schedule {name}\n\n[Timer]\n"
            f"OnCalendar={d['schedule']}\nPersistent={str(d['persistent']).lower()}\n\n"
            "[Install]\nWantedBy=timers.target\n")

def build_override_text(d):
    sections={}
    baseline_defaults={
        ("Unit","After"): "network.target",
        ("Unit","StartLimitBurst"): "0",
        ("Service","Restart"): "no",
        ("Service","RestartSec"): "100ms",
        ("Service","TimeoutStartSec"): "90s",
        ("Service","TimeoutStopSec"): "90s",
        ("Service","RuntimeDirectoryPreserve"): "no",
        ("Service","KillSignal"): "SIGTERM",
        ("Service","SendSIGKILL"): "yes",
        ("Service","KillMode"): "control-group",
        ("Service","StandardOutput"): "journal",
        ("Service","StandardError"): "inherit",
        ("Service","User"): "root",
        ("Service","Nice"): "0",
        ("Service","UMask"): "0022",
        ("Service","PrivateTmp"): "false",
        ("Service","ProtectSystem"): "no",
        ("Service","ProtectHome"): "no",
        ("Service","NoNewPrivileges"): "false",
    }
    for (section,key),value in d.get("service",{}).items():
        identity=(section,key)
        if identity in baseline_defaults and value==baseline_defaults[identity]:
            if d.get("edit_task") and identity in d.get("source_keys",set()):
                sections.setdefault(section,[]).append((key,value))
            continue
        if value!="":
            sections.setdefault(section,[]).append((key,value))
    section=None
    for raw in d.get("additional_directives","").splitlines():
        line=raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section=line[1:-1]
            continue
        if section and "=" in line:
            key,value=line.split("=",1)
            sections.setdefault(section,[]).append((key.strip(),value.strip()))
    sections.setdefault("Unit",[]).append(("Description",d["description"] or d["name"]))
    lines=[]
    for section in ("Unit","Service","Install","Timer"):
        entries=sections.get(section)
        if not entries:
            continue
        if lines:
            lines.append("")
        lines.append(f"[{section}]")
        seen=set()
        for key,value in entries:
            if key not in seen:
                lines.append(f"{key}={value}")
                seen.add(key)
    return "\n".join(lines).rstrip()+"\n"

def ensure_crontab():
    cron = shutil.which("crontab")
    if cron:
        units = ("cronie", "cron", "crond")
        for unit in units:
            result = subprocess.run(
                ["pkexec", "systemctl", "enable", "--now", unit],
                text=True, capture_output=True,
            )
            if result.returncode == 0:
                break
        return cron
    managers = [
        ("apt-get", ["apt-get", "update"], ["apt-get", "install", "-y", "cron"]),
        ("dnf", None, ["dnf", "install", "-y", "cronie"]),
        ("yum", None, ["yum", "install", "-y", "cronie"]),
        ("zypper", None, ["zypper", "--non-interactive", "install", "cron"]),
        ("pacman", None, ["pacman", "-Sy", "--noconfirm", "cronie"]),
    ]
    for executable_name, update, install in managers:
        if not shutil.which(executable_name):
            continue
        if update:
            result = subprocess.run(["pkexec", *update], text=True, capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or "Could not refresh package metadata.")
        result = subprocess.run(["pkexec", *install], text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Could not install the cron service.")
        cron = shutil.which("crontab")
        if cron:
            return cron
        raise RuntimeError("Cron was installed, but 'crontab' is not available yet. Sign out or restart the session.")
    raise FileNotFoundError(
        "No supported package manager was found. Install cron/cronie, then create the task again."
    )

def create_task(d,context=None):
    k = d["kind"]; name = d["name"]; cmd = d["command"]
    if not re.fullmatch(r"[A-Za-z0-9_.@:-]+", name):
        raise ValueError("Use letters, numbers, dot, underscore, @, colon or hyphen in task names.")
    if not cmd: raise ValueError("Command is required.")
    if d.get("review_edited") and d.get("review_text","").strip():
        review=d["review_text"]
        if k in ("system-service","user-service","system-timer","user-timer"):
            sections=parse_unit_text(review)
            required="Timer" if k in ("system-timer","user-timer") else "Service"
            if required not in sections:
                raise ValueError(f"The review must contain a [{required}] section.")
        elif k in ("user-cron","system-cron"):
            if len(review.splitlines()) < 1:
                raise ValueError("The review is empty.")
    if k == "user-cron":
        if context:
            out,err,rc=context.run(["crontab","-l"])
            if rc and "no crontab" not in err.lower(): out=""
            expressions="\n".join(f"{line} {cmd}" for line in d["schedule"].splitlines() if line.strip())
            content=(out.rstrip()+"\n" if out.strip() else "")+f"{cron_name_comment(name)}\n{expressions}\n"
            _,err,rc=context.run(["crontab","-"],content)
            if rc: raise RuntimeError(err or "Remote crontab rejected the schedule.")
            return
        cron = ensure_crontab()
        old, _, rc = run([cron, "-l"])
        if rc != 0: old = ""
        expressions = "\n".join(f"{line} {cmd}" for line in d["schedule"].splitlines() if line.strip())
        if d.get("review_edited"):
            review=d["review_text"].rstrip()
            review_lines=review.splitlines()
            if not (review_lines and review_lines[0].strip().startswith(CRON_NAME_PREFIX)):
                review=f"{cron_name_comment(name)}\n{review}"
            content=(old.rstrip()+"\n" if old.strip() else "")+review+"\n"
        else:
            content=(old.rstrip()+"\n" if old.strip() else "")+f"{cron_name_comment(name)}\n{expressions}\n"
        _, err, rc = run([cron, "-"], content)
        if rc: raise RuntimeError(err or "Crontab rejected the generated schedule.")
        installed, verify_err, verify_rc = run([cron, "-l"])
        if verify_rc or content.strip() not in installed.strip():
            raise RuntimeError(verify_err or "Crontab did not retain the generated schedule.")
        return
    if k in ("system-cron","periodic"):
        if k == "system-cron":
            path = Path("/etc/cron.d") / name
            expressions = "\n".join(
                f"{line} {d['user'] or 'root'} {cmd}" for line in d["schedule"].splitlines() if line.strip()
            )
            content = d["review_text"].rstrip()+"\n" if d.get("review_edited") else f"{cron_name_comment(name)}\n{expressions}\n"
        else:
            path = Path("/etc") / f"cron.{d['period']}" / name
            content = d["review_text"].rstrip()+"\n" if d.get("review_edited") else f"#!/bin/sh\n# Linux Task Scheduler\n{cmd}\n"
        if context:
            context.write_text(str(path),content,privileged=True)
        else:
            privileged_write(path, content)
        if k == "periodic":
            if context:
                _,err,rc=context.run(context.privileged_prefix()+["chmod","+x",str(path)])
                if rc: raise RuntimeError(err or "Could not make the remote periodic task executable.")
            else:
                subprocess.run(["pkexec","chmod","+x",str(path)],check=False)
        return
    user = k.startswith("user-")
    remote_home=f"/home/{getattr(context,'user','')}" if context else ""
    base = (remote_home+"/.config/systemd/user" if user and context
            else str(Path.home()/".config/systemd/user") if user else "/etc/systemd/system")
    service = name if name.endswith(".service") else name + ".service"
    service_text=build_service_text(d)
    if d.get("review_edited"):
        review=d["review_text"]
        marker="\n--- timer ---\n"
        service_text=(review.split(marker,1)[0].rstrip()+"\n" if marker in review else review.rstrip()+"\n")
    sp = str(Path(base)/service)
    if context:
        if user: context.run(["mkdir","-p",str(base)])
        context.write_text(sp,service_text,privileged=not user)
    elif user:
        Path(base).mkdir(parents=True,exist_ok=True); Path(sp).write_text(service_text)
    else: privileged_write(Path(sp),service_text)
    is_timer = k in ("system-timer","user-timer")
    if is_timer:
        timer = service.removesuffix(".service") + ".timer"
        timer_text = build_timer_text(d)
        if d.get("review_edited"):
            review=d["review_text"]
            marker="\n--- timer ---\n"
            if marker in review:
                timer_text=review.split(marker,1)[1].rstrip()+"\n"
            elif "[Timer]" in parse_unit_text(review):
                timer_text=review.rstrip()+"\n"
        tp = str(Path(base)/timer)
        if context:
            context.write_text(tp,timer_text,privileged=not user)
        elif user: Path(tp).write_text(timer_text)
        else: privileged_write(Path(tp),timer_text)
    ctl = ["systemctl","--user"] if user else ["systemctl"]
    (context.run if context else run)((context.privileged_prefix() if not user and context else [])+ctl+["daemon-reload"])
    if d["enabled"]:
        target = service.removesuffix(".service")+".timer" if is_timer else service
        if context:
            _,err,rc=context.run((context.privileged_prefix() if not user else [])+ctl+["enable","--now",target])
        elif user:
            _,err,rc = run(ctl+["enable","--now",target])
        else:
            p = subprocess.run(["pkexec"]+ctl+["enable","--now",target],text=True,capture_output=True)
            _,err,rc = p.stdout,p.stderr,p.returncode
        if rc: raise RuntimeError(err or "Could not enable unit.")

def update_task(task, d,context=None):
    if task.kind in SYSTEMD_KINDS:
        path = Path(task.location)
        if not context and not path.exists(): raise FileNotFoundError(f"Unit file not found: {path}")
        user = task.kind.startswith("user-")
        is_timer = task.kind in ("timer","user-timer")
        unit_name=task.details.get("Unit",path.name)
        write_mode=d.get("unit_write_mode","core")
        if write_mode=="override":
            base_dir = (Path(f"/home/{context.user}/.config/systemd/user") if context and user
                        else Path.home()/".config/systemd/user" if user
                        else Path("/etc/systemd/system"))
            target_path = base_dir/(unit_name+".d")/"override.conf"
        else:
            target_path = path if str(path).startswith(("/etc/systemd","/usr/lib/systemd","/lib/systemd","/usr/local/lib/systemd")) else writable_unit_path(task)
        target_service = target_path
        if is_timer:
            if write_mode=="override":
                base_dir = (Path(f"/home/{context.user}/.config/systemd/user") if context and user
                            else Path.home()/".config/systemd/user" if user
                            else Path("/etc/systemd/system"))
                service_name=unit_name.removesuffix(".timer")+".service"
                target_service=base_dir/(service_name+".d")/"override.conf"
            else:
                target_service=target_path.with_name(target_path.name.removesuffix(".timer")+".service")
        if is_timer:
            timer_text = d["review_text"].rstrip()+"\n" if d.get("review_edited") else build_timer_text(d)
            if d.get("review_edited"):
                marker="\n--- timer ---\n"
                if marker in timer_text:
                    timer_text=timer_text.split(marker,1)[1].rstrip()+"\n"
            if write_mode=="override" and not d.get("review_edited"):
                timer_text=merge_unit_text("",{
                    ("Timer","OnCalendar"):d["schedule"],
                    ("Timer","Persistent"):str(d["persistent"]).lower(),
                })
            else:
                timer_original = context.read_text(str(path)) if context else path.read_text(errors="replace")
                timer_text = merge_unit_text(timer_original, {
                    ("Unit", "Description"): d["description"] or f"Schedule {d['name']}",
                    ("Timer", "OnCalendar"): d["schedule"],
                    ("Timer", "Persistent"): str(d["persistent"]).lower(),
                })
            if context:
                if user: context.run(["mkdir","-p",str(target_path.parent)])
                context.write_text(str(target_path),timer_text,privileged=not user)
            elif user:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_text(timer_text)
            else: privileged_write(target_path,timer_text)
            service_path = path.with_name(path.name.removesuffix(".timer")+".service")
        else:
            service_path = path
        try:
            original = context.read_text(str(service_path)) if context else service_path.read_text(errors="replace")
        except OSError:
            original = ""
        parsed_original = parse_unit_text(original)
        updates = {
            key: value for key, value in d.get("service", {}).items()
            if value != "" or unit_value(parsed_original, key[0], key[1]) != ""
        }
        updates[("Unit", "Description")] = d["description"] or d["name"]
        updates[("Service", "ExecStart")] = d["command"]
        section=None
        for raw in d.get("additional_directives","").splitlines():
            line=raw.strip()
            if line.startswith("[") and line.endswith("]"):
                section=line[1:-1]
            elif section and "=" in line:
                key,value=line.split("=",1)
                updates[(section,key.strip())]=value.strip()
        if d.get("review_edited"):
            review=d["review_text"]
            marker="\n--- timer ---\n"
            service_text=review.split(marker,1)[0].rstrip()+"\n" if marker in review else review.rstrip()+"\n"
        elif write_mode=="override":
            service_text=build_override_text(d)
        else:
            service_text = merge_unit_text(original, updates) if original else build_service_text(d)
        if context:
            if user: context.run(["mkdir","-p",str(target_service.parent)])
            context.write_text(str(target_service),service_text,privileged=not user)
        elif user:
            target_service.parent.mkdir(parents=True, exist_ok=True)
            target_service.write_text(service_text)
        else: privileged_write(target_service,service_text)
        ctl = ["systemctl","--user"] if user else ["systemctl"]
        if context:
            context.run((context.privileged_prefix() if not user else [])+ctl+["daemon-reload"])
        else:
            run(ctl+["daemon-reload"])
        return
    if task.kind in ("cron", "system-cron"):
        if task.kind == "cron":
            cron = "crontab" if context else executable("crontab")
            source, err, rc = (context.run if context else run)([cron, "-l"])
            if rc: raise RuntimeError(err or "Could not read the current crontab.")
        else:
            path = Path(task.location)
            source = context.read_text(str(path)) if context else path.read_text(errors="replace")
        raw = task.details.get("Raw entry", "")
        lines = source.splitlines()
        if d.get("review_edited") and d.get("review_text","").strip():
            content=d["review_text"].rstrip()+"\n"
        else:
            matches = [index for index, line in enumerate(lines) if line.strip() == raw.strip()]
            if not matches:
                raise RuntimeError("The original cron entry changed while it was open. Refresh and try again.")
            index = matches[0]
            start=index
            if start>0 and lines[start-1].strip().startswith(CRON_NAME_PREFIX):
                start-=1
            lines[start:index+1] = [cron_name_comment(d["name"])] + [
                f"{schedule} {d['user'] or 'root'} {d['command']}" if task.kind == "system-cron"
                else f"{schedule} {d['command']}"
                for schedule in d["schedule"].splitlines() if schedule.strip()
            ]
            content = "\n".join(lines).rstrip() + "\n"
        if task.kind == "cron":
            _, err, rc = (context.run if context else run)([cron, "-"], content)
            if rc: raise RuntimeError(err or "Could not update the crontab.")
        else:
            if context: context.write_text(str(path),content,privileged=True)
            else: privileged_write(path, content)
        return
    if task.kind == "periodic":
        path = Path(task.location)
        content=f"#!/bin/sh\n{cron_name_comment(d['name'])}\n{d['command']}\n"
        if context: context.write_text(str(path),content,privileged=True)
        else: privileged_write(path,content)
        return
    raise RuntimeError("This item is not currently editable through the task wizard.")

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP); self.resize(1480,880); self.setMinimumSize(760,480)
        logo=Path(__file__).with_name("Logo.png")
        if logo.is_file():
            self.setWindowIcon(QIcon(str(logo)))
        self.tasks=[]; self.current=None; self.thread=None; self.worker=None
        self.remote=None; self._closing=False
        self.pending_refresh=False
        self.loaded_categories=set()
        self.action_refresh_timer=QTimer(self)
        self.action_refresh_timer.setSingleShot(True)
        self.action_refresh_timer.timeout.connect(self.refresh)
        self.build()
        self.refresh()
        self.poller = QTimer(self); self.poller.setInterval(15000); self.poller.timeout.connect(self.refresh); self.poller.start()
    def build(self):
        left_panel=QWidget(); left_panel.setMinimumWidth(210); left_panel.setMaximumWidth(320)
        left_layout=QVBoxLayout(left_panel); left_layout.setContentsMargins(0,0,0,0)
        self.tree=QTreeWidget(); self.tree.setHeaderHidden(True); self.tree.setMinimumWidth(210); self.tree.setMaximumWidth(320)
        self.root=QTreeWidgetItem(["Task Scheduler (Local)"]); self.root.setData(0,Qt.ItemDataRole.UserRole,"all"); self.tree.addTopLevelItem(self.root)
        root=self.root
        g=QTreeWidgetItem(root,["Task Scheduler Library"])
        for sub,items in [("Crontab",["Crontab"]),
                          ("Systemd",["Systemd Services","Systemd Timers"]),
                          ("Startup & Login",["Shell Startup","Desktop Autostart"])]:
            s=QTreeWidgetItem(g,[sub])
            s.setData(0,Qt.ItemDataRole.UserRole,sub)
            for item in items: QTreeWidgetItem(s,[item]).setData(0,Qt.ItemDataRole.UserRole,item)
        root.setExpanded(True); g.setExpanded(True)
        for i in range(g.childCount()): g.child(i).setExpanded(True)
        self.tree.currentItemChanged.connect(self.tree_changed)
        left_layout.addWidget(self.tree,1)
        help_layout=QHBoxLayout()
        self.help_button=QToolButton(); self.help_button.setText("?"); self.help_button.setToolTip("Application help")
        self.help_button.setFixedSize(30,30); self.help_button.clicked.connect(self.show_help)
        help_layout.addWidget(self.help_button); help_layout.addStretch()
        left_layout.addLayout(help_layout)
        center=QWidget(); v=QVBoxLayout(center); v.setContentsMargins(4,4,4,4)
        self.heading=QLabel("Task Scheduler Summary"); self.heading.setStyleSheet("font-size:15px;font-weight:600;padding:4px"); v.addWidget(self.heading)
        row=QHBoxLayout(); self.search=QLineEdit()
        self.search.setPlaceholderText('Apply a display filter...')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter); row.addWidget(self.search)
        self.count=QLabel("0 items"); row.addWidget(self.count); v.addLayout(row)
        self.model=TaskModel(); self.proxy=QSortFilterProxyModel(self); self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive); self.proxy.setFilterKeyColumn(-1)
        self.table=QTableView(); self.table.setModel(self.proxy); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True); self.table.verticalHeader().hide()
        h=self.table.horizontalHeader(); h.setSectionResizeMode(QHeaderView.ResizeMode.Interactive); h.setStretchLastSection(False)
        for i,w in enumerate([250,90,230,150,170,100]): h.resizeSection(i,w)
        self.table.selectionModel().currentRowChanged.connect(self.selected)
        self.table.doubleClicked.connect(self.edit)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_table_filter_menu)
        self.table_stack=QStackedWidget()
        self.table_stack.addWidget(self.table)
        self.empty_state=QLabel("Nothing is running here.")
        self.empty_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_state.setStyleSheet("color:palette(window-text);font-size:18px;padding:40px")
        self.table_stack.addWidget(self.empty_state)
        self.loading_state=LoadingLabel()
        self.table_stack.addWidget(self.loading_state)
        detail_splitter=QSplitter(Qt.Orientation.Vertical)
        detail_splitter.addWidget(self.table_stack)
        self.tabs=QTabWidget()
        self.summary=QPlainTextEdit(); self.summary.setReadOnly(True)
        config_page=QWidget(); config_layout=QVBoxLayout(config_page)
        config_tools=QHBoxLayout()
        self.save_config=QPushButton("Save Configuration")
        self.save_config.clicked.connect(self.save_selected_config)
        self.advanced_config=QPushButton("Advanced Editor...")
        self.advanced_config.clicked.connect(self.open_advanced_config)
        self.external_editor=QPushButton("Open in External Editor...")
        self.external_editor.clicked.connect(self.open_external_editor)
        config_tools.addStretch()
        config_tools.addWidget(self.external_editor)
        config_tools.addWidget(self.advanced_config)
        config_tools.addWidget(self.save_config)
        config_layout.addLayout(config_tools)
        self.config=QPlainTextEdit()
        config_layout.addWidget(self.config)
        self.tabs.addTab(self.summary,"Summary")
        self.tabs.addTab(config_page,"Configuration")
        detail_splitter.addWidget(self.tabs)
        detail_splitter.setStretchFactor(0,3); detail_splitter.setStretchFactor(1,2)
        detail_splitter.setChildrenCollapsible(False)
        v.addWidget(detail_splitter,1)
        self.actions=QFrame(); self.actions.setMinimumWidth(195); self.actions.setMaximumWidth(245)
        self.actions.setStyleSheet("QFrame{background:palette(alternate-base);border:1px solid palette(mid)} QPushButton{text-align:left;padding:6px;border:0;background:transparent} QPushButton:hover{background:palette(midlight)}")
        av=QVBoxLayout(self.actions); av.addWidget(QLabel("<b>Actions</b>"))
        button_actions = [("Connect to Server...",self.connect_server),("Create Task...",self.create),("Refresh",self.refresh),
                          ("Start",self.start),("Stop",self.stop),("Enable",self.enable),
                          ("Disable",self.disable),("Restart",self.restart),("Reload",self.reload),
                          ("Mask",self.mask_or_unmask),("Edit...",self.edit),
                          ("Run Now",self.run_crontab_now),
                          ("Delete Crontab Entry",self.delete_crontab),
                          ("Delete Systemd Entry",self.delete_systemd_entry),
                          ("Open File Location",self.open_file_location)]
        self.connect_button=None
        self.btn_delete_crontab=None
        self.btn_open_file_location=None
        self.btn_delete_systemd=None
        self.btn_run_now=None
        for txt,fn in button_actions:
            b=QPushButton(txt); b.clicked.connect(fn); av.addWidget(b)
            if txt not in ("Connect to Server...","Create Task...","Refresh","Open File Location","Delete Crontab Entry","Delete Systemd Entry","Mask","Restart","Reload","Run Now"):
                setattr(self, "btn_"+txt.rstrip(".").lower(),b)
            elif txt=="Connect to Server...": self.connect_button=b
            elif txt=="Delete Crontab Entry": self.btn_delete_crontab=b
            elif txt=="Open File Location": self.btn_open_file_location=b
            elif txt=="Delete Systemd Entry": self.btn_delete_systemd=b
            elif txt=="Mask":
                self.btn_mask=b
            elif txt=="Restart":
                self.btn_restart=b
            elif txt=="Reload":
                self.btn_reload=b
            elif txt=="Run Now":
                self.btn_run_now=b
        av.addStretch()
        self.special_button=QPushButton("Systemd Special...")
        self.special_button.clicked.connect(self.open_systemd_special)
        av.addWidget(self.special_button)
        self.session_button=QPushButton("Connect to Session...")
        self.session_button.clicked.connect(self.connect_to_session)
        av.addWidget(self.session_button)
        split=QSplitter(Qt.Orientation.Horizontal); split.addWidget(left_panel); split.addWidget(center); split.addWidget(self.actions)
        split.setSizes([245,980,220]); split.setChildrenCollapsible(False); self.setCentralWidget(split)
        self.setStyleSheet("QTreeWidget,QTableView,QPlainTextEdit{border:1px solid palette(mid);background:palette(base)} QTreeWidget::item{padding:4px} QTableView::item{padding:5px} QTreeWidget::item:selected,QTableView::item:selected{background:palette(highlight);color:palette(highlighted-text)} QLineEdit{padding:6px}")
        self.tree.setCurrentItem(root); self.update_buttons()
    def refresh(self):
        if getattr(self,"_closing",False): return
        if self.thread is not None:
            self.pending_refresh=True
            return
        self.pending_refresh=False
        cat=self.category()
        if cat not in self.loaded_categories:
            self.table_stack.setCurrentWidget(self.loading_state)
        self.thread=QThread(self)
        self.worker=Worker(self.remote)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run); self.worker.done.connect(self.loaded)
        self.worker.done.connect(self.thread.quit)
        self.thread.finished.connect(self.refresh_finished)
        self.thread.start()
    def loaded(self,rows,_error):
        if getattr(self,"_closing",False): return
        selected_key=self.selection_key(self.current) if self.current else None
        def scroll_position(widget):
            bar=widget.verticalScrollBar()
            return (bar.value()/bar.maximum() if bar.maximum()>0 else 0,bar.value())
        summary_scroll=scroll_position(self.summary)
        config_scroll=scroll_position(self.config)
        self.tasks=rows
        self.loaded_categories.update({
            "all","Crontab","Systemd","Systemd Services","Systemd Timers",
            "Startup & Login","Shell Startup","Desktop Autostart",
            "User Crontab","System Cron","Periodic Cron",
            "User Systemd Services","User Systemd Timers",
        })
        self.filter()
        if selected_key:
            self.reselect_key(selected_key)
        def restore_scroll(widget,state):
            ratio,previous=state
            bar=widget.verticalScrollBar()
            bar.setValue(previous if previous<=bar.maximum() else round(bar.maximum()*ratio))
        restore_scroll(self.summary,summary_scroll)
        restore_scroll(self.config,config_scroll)
    def selection_key(self,task):
        if not task: return None
        return (task.kind,task.name,task.location)
    def reselect_key(self,key):
        for row,task in enumerate(self.model.rows):
            if self.selection_key(task)==key:
                index=self.model.index(row,0)
                proxy_index=self.proxy.mapFromSource(index)
                self.table.setCurrentIndex(proxy_index)
                self.table.scrollTo(proxy_index)
                self.selected(proxy_index,QModelIndex())
                return
    def refresh_finished(self):
        worker=self.worker
        if getattr(self,"_closing",False):
            thread=self.thread
            self.thread=None
            self.worker=None
            if worker is not None:
                worker.setParent(None)
                worker.deleteLater()
            if thread is not None and not thread.isRunning():
                thread.setParent(None)
                thread.deleteLater()
            return
        thread=self.thread
        self.thread=None
        self.worker=None
        if worker is not None:
            worker.setParent(None)
            worker.deleteLater()
        if thread is not None and not thread.isRunning():
            thread.setParent(None)
            thread.deleteLater()
        if self.pending_refresh:
            self.pending_refresh=False
            QTimer.singleShot(0,self.refresh)
    def reselect_unit(self,unit):
        for row in range(self.model.rowCount()):
            task=self.model.rows[row]
            if task.details.get("Unit")==unit:
                index=self.model.index(row,0)
                proxy_index=self.proxy.mapFromSource(index)
                self.table.setCurrentIndex(proxy_index)
                self.table.scrollTo(proxy_index)
                self.selected(proxy_index,QModelIndex())
                return
    def category(self):
        i=self.tree.currentItem()
        return i.data(0,Qt.ItemDataRole.UserRole) if i else "all"
    def tree_changed(self,item,_old):
        if item: self.heading.setText(item.text(0)); self.filter()
    def filter(self):
        cat=self.category(); q=self.search.text().strip(); rows=self.tasks
        combined_sources={
            "Crontab":{"User Crontab","System Cron","Periodic Cron"},
            "Systemd":{"Systemd Services","User Systemd Services","Systemd Timers","User Systemd Timers"},
            "Systemd Services":{"Systemd Services","User Systemd Services"},
            "Systemd Timers":{"Systemd Timers","User Systemd Timers"},
            "Startup & Login":{"Shell Startup","Desktop Autostart"},
        }
        if cat not in ("all",None):
            sources=combined_sources.get(cat,{cat})
            rows=[t for t in rows if t.source in sources]
        if q: rows=[t for t in rows if matches_search(t,q)]
        self.model.set_rows(rows); self.count.setText(f"{len(rows)} items"); self.current=None
        if cat not in (None,"all") and cat not in self.loaded_categories and self.thread is not None:
            self.table_stack.setCurrentWidget(self.loading_state)
        else:
            self.table_stack.setCurrentWidget(self.empty_state if not rows else self.table)
        self.summary.setPlainText(
            f"Task Scheduler overview\n\nDiscovered entries: {len(self.tasks)}\n"
            f"Displayed: {len(rows)}\n\nSelect an item to view its summary and recent logs."
        )
        self.config.clear(); self.update_buttons()
    def selected(self,idx,_old):
        if not idx.isValid(): return
        t=self.model.rows[self.proxy.mapToSource(idx).row()]; self.current=t
        summary = [
            f"Name: {t.name}", f"Source: {t.source}", f"Status: {t.status or 'Not running'}",
            f"Startup: {readable_unit_state(t.details.get('Unit file state', '')) if t.kind in SYSTEMD_KINDS else ('Enabled' if t.enabled else 'Disabled') if t.enabled is not None else '—'}",
            f"User: {t.user or 'System'}", f"Description: {t.description or '—'}",
            f"Trigger / Schedule: {t.schedule or '—'}", f"Command: {t.command or '—'}",
            f"Location: {t.location or '—'}", "", "Recent log", "──────────", self.logs_for(t),
        ]
        self.summary.setPlainText("\n".join(summary))
        self.config.setPlainText(self.source_for(t))
        self.update_buttons()

    def show_table_filter_menu(self,position):
        index=self.table.indexAt(position)
        if not index.isValid():
            return
        source_index=self.proxy.mapToSource(index)
        if not source_index.isValid():
            return
        task=self.model.rows[source_index.row()]
        column=index.column()
        fields=("name","status","trigger","startup","source","owner")
        field=fields[column] if column < len(fields) else "name"
        value=[
            task.name,task.status or "",task.schedule or "", 
            readable_unit_state(task.details.get("Unit file state","")) if task.kind in SYSTEMD_KINDS
            else ("Enabled" if task.enabled else "Disabled") if task.enabled is not None else "",
            task.source,task.user,
        ][column] if column < 6 else task.name
        value=str(value).strip()
        if not value:
            return
        expression=f"{field}:{value}" if " " not in value else f'{field}:"{value}"'

        menu=QMenu(self)
        submenu=menu.addMenu("Prepare as Filter")
        prepare_actions={
            "Selected": expression,
            "Not Selected": f"!({expression})",
            "AND Selected": f"&& {expression}",
            "AND NOT Selected": f"&& !({expression})",
            "OR Selected": f"|| {expression}",
            "OR NOT Selected": f"|| !({expression})",
        }
        for label,suffix in prepare_actions.items():
            action=submenu.addAction(label)
            action.triggered.connect(lambda _checked=False,suffix=suffix: self.prepare_search_filter(suffix))

        apply_menu=menu.addMenu("Apply as Filter")
        apply_actions={
            "Selected": expression,
            "Not Selected": f"!({expression})",
            "AND Selected": expression,
            "AND NOT Selected": f"!({expression})",
            "OR Selected": expression,
            "OR NOT Selected": f"!({expression})",
        }
        for label,part in apply_actions.items():
            action=apply_menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False,label=label,part=part:
                self.apply_search_filter(part,label)
            )
        menu.exec(self.table.viewport().mapToGlobal(position))

    def prepare_search_filter(self,suffix):
        current=self.search.text().strip()
        if suffix.startswith(("&&","||")):
            operator=suffix.split(" ",1)[0]
            part=suffix[len(operator):].strip()
            prepared=f"{current} {operator} {part}" if current else part
        elif suffix.startswith("!"):
            prepared=f"{current} && {suffix}" if current else suffix
        else:
            prepared=suffix
        self.search.setText(prepared)
        self.search.setFocus()

    def apply_search_filter(self,expression,mode):
        current=self.search.text().strip()
        if mode=="AND Selected":
            prepared=f"{current} && {expression}" if current else expression
        elif mode=="AND NOT Selected":
            prepared=f"{current} && !({expression})" if current else f"!({expression})"
        elif mode=="OR Selected":
            prepared=f"{current} || {expression}" if current else expression
        elif mode=="OR NOT Selected":
            prepared=f"{current} || !({expression})" if current else f"!({expression})"
        elif mode=="Not Selected":
            prepared=f"!({expression})"
        else:
            prepared=expression
        self.search.setText(prepared)
    def update_buttons(self):
        t=self.current; unit=bool(t and t.kind in SYSTEMD_KINDS)
        process=bool(t and t.kind in ("service","user-service"))
        state=t.details.get("Unit file state","") if t else ""
        startup=bool(t and t.source in ("Shell Startup","Desktop Autostart"))
        cron=bool(t and t.kind in ("cron","system-cron"))
        category=self.category() or ""
        cron_category=category=="Crontab"
        startup_category=category in ("Shell Startup","Desktop Autostart","Startup & Login")
        self.btn_start.setEnabled(bool(unit and t.status != "Running"))
        self.btn_stop.setEnabled(bool(unit and t.status == "Running"))
        if getattr(self,"btn_restart",None):
            self.btn_restart.setEnabled(process)
            self.btn_restart.setVisible(process)
        if getattr(self,"btn_reload",None):
            self.btn_reload.setEnabled(bool(process and t.status=="Running"))
            self.btn_reload.setVisible(process)
        self.btn_enable.setEnabled(bool(unit and state not in ("enabled","enabled-runtime","static","indirect","generated")))
        self.btn_disable.setEnabled(bool(unit and state in ("enabled","enabled-runtime")))
        self.btn_disable.setVisible(not cron_category)
        if getattr(self,"btn_mask",None):
            masked=state=="masked"
            self.btn_mask.setText("Unmask" if masked else "Mask")
            self.btn_mask.setVisible(unit)
            self.btn_mask.setEnabled(unit)
        self.btn_edit.setEnabled(bool(t and t.kind in SYSTEMD_KINDS | {"cron","system-cron","periodic"}))
        if getattr(self,"btn_delete_crontab",None):
            self.btn_delete_crontab.setVisible(cron_category)
            self.btn_delete_crontab.setEnabled(cron)
        if getattr(self,"btn_run_now",None):
            self.btn_run_now.setVisible(cron_category)
            self.btn_run_now.setEnabled(cron)
        if getattr(self,"btn_delete_systemd",None):
            self.btn_delete_systemd.setVisible(bool(unit or category.startswith("Systemd")))
            self.btn_delete_systemd.setEnabled(unit)
        if getattr(self,"btn_open_file_location",None):
            self.btn_open_file_location.setVisible(startup_category)
            self.btn_open_file_location.setEnabled(bool(t and startup))
        self.save_config.setEnabled(bool(t and self.can_edit_source(t)))
        self.advanced_config.setEnabled(bool(t and self.can_edit_source(t)))
    def unit_action(self,verb):
        t=self.current
        if not t:return
        if QMessageBox.question(self,"Confirm",f"{verb.title()} {t.name}?") != QMessageBox.StandardButton.Yes:return
        user=t.kind.startswith("user-"); unit=t.details.get("Unit",t.name)
        args=["systemctl"]+(["--user"] if user else [])+[verb,unit]
        if self.remote:
            if not user: args=self.remote.privileged_prefix()+args
            _,err,rc=self.remote.run(args)
        elif user: _,err,rc=run(args)
        else:
            p=subprocess.run(["pkexec"]+args,text=True,capture_output=True); _,err,rc=p.stdout,p.stderr,p.returncode
        if rc:
            QMessageBox.warning(self,"systemd operation failed",err or f"Exit code {rc}")
            return
        if verb == "stop":
            t.status=""
        elif verb == "start":
            t.status="Running"
        elif verb == "enable":
            t.details["Unit file state"]="enabled"; t.enabled=True
        elif verb == "disable":
            t.details["Unit file state"]="disabled"; t.enabled=False
        index=self.table.currentIndex()
        if index.isValid():
            source_index=self.proxy.mapToSource(index)
            self.model.dataChanged.emit(source_index,source_index)
        self.summary.setPlainText(
            self.summary.toPlainText().replace(
                "Status: Running" if verb == "stop" else "Status: Not running",
                "Status: Not running" if verb == "stop" else "Status: Running",
                1,
            )
        )
        self.update_buttons()
        self.pending_refresh=True
        QTimer.singleShot(350,self.refresh)
        self.action_refresh_timer.start(2200)
    def start(self): self.unit_action("start")
    def stop(self): self.unit_action("stop")
    def restart(self): self.unit_action("restart")
    def reload(self): self.unit_action("reload")
    def enable(self): self.unit_action("enable")
    def disable(self): self.unit_action("disable")
    def mask_or_unmask(self):
        t=self.current
        if not t or t.kind not in SYSTEMD_KINDS:
            return
        state=t.details.get("Unit file state","")
        verb="unmask" if state=="masked" else "mask"
        unit=t.details.get("Unit",t.name)
        answer=QMessageBox.question(
            self,f"{verb.title()} Systemd Unit",
            f"{verb.title()} “{unit}”?"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        user=t.kind.startswith("user-")
        unit_name=unit if unit.endswith(".service") or unit.endswith(".timer") else unit+".service"
        unit=unit_name
        fragment=Path(t.location) if t.location and t.location not in ("", "/dev/null") else None
        backup_candidates=[]
        if fragment:
            backup_candidates=[fragment.with_name(fragment.name+".lts-mask-backup")]
        else:
            backup_candidates=[
                Path.home()/".config/systemd/user"/(unit_name+".lts-mask-backup"),
                Path("/etc/systemd/system")/(unit_name+".lts-mask-backup"),
            ]

        def local_backup_mask():
            if user and fragment and fragment.is_file() and not fragment.is_symlink():
                backup=backup_candidates[0]
                shutil.copy2(fragment,backup)
                fragment.unlink()
            elif fragment and fragment.is_file() and not fragment.is_symlink():
                backup=backup_candidates[0]
                cp=subprocess.run(["pkexec","cp","-p","--",str(fragment),str(backup)],text=True,capture_output=True)
                if cp.returncode:
                    raise RuntimeError(cp.stderr.strip() or "Could not preserve the existing unit file.")
                rm=subprocess.run(["pkexec","rm","-f","--",str(fragment)],text=True,capture_output=True)
                if rm.returncode:
                    raise RuntimeError(rm.stderr.strip() or "Could not remove the existing unit file.")

        def local_backup_unmask():
            for backup in backup_candidates:
                if backup.is_file():
                    if user:
                        shutil.copy2(backup,Path(t.location) if t.location not in ("", "/dev/null") else backup.with_name(backup.name.removesuffix(".lts-mask-backup")))
                        backup.unlink()
                    else:
                        target=backup.with_name(backup.name.removesuffix(".lts-mask-backup"))
                        cp=subprocess.run(["pkexec","cp","-p","--",str(backup),str(target)],text=True,capture_output=True)
                        if cp.returncode:
                            raise RuntimeError(cp.stderr.strip() or "Could not restore the existing unit file.")
                        subprocess.run(["pkexec","rm","-f","--",str(backup)],text=True,capture_output=True)
                    break

        def remote_backup_mask():
            if fragment:
                backup=backup_candidates[0]
                check=self.remote.run(["test","-f",str(fragment)])
                if check[2]==0:
                    if user:
                        _,err,rc=self.remote.run(["cp","-p","--",str(fragment),str(backup)])
                        if rc: raise RuntimeError(err or "Could not preserve the existing remote unit file.")
                        _,err,rc=self.remote.run(["rm","-f","--",str(fragment)])
                    else:
                        _,err,rc=self.remote.run(self.remote.privileged_prefix()+["cp","-p","--",str(fragment),str(backup)])
                        if rc: raise RuntimeError(err or "Could not preserve the existing remote unit file.")
                        _,err,rc=self.remote.run(self.remote.privileged_prefix()+["rm","-f","--",str(fragment)])
                    if rc: raise RuntimeError(err or "Could not remove the existing remote unit file.")

        def remote_backup_unmask():
            for backup in backup_candidates:
                _,_,exists=self.remote.run(["test","-f",str(backup)])
                if exists==0:
                    target=backup.with_name(backup.name.removesuffix(".lts-mask-backup"))
                    _,err,rc=self.remote.run(self.remote.privileged_prefix()+["cp","-p","--",str(backup),str(target)])
                    if rc: raise RuntimeError(err or "Could not restore the existing remote unit file.")
                    self.remote.run(self.remote.privileged_prefix()+["rm","-f","--",str(backup)])
                    break

        try:
            if verb=="mask":
                if self.remote: remote_backup_mask()
                else: local_backup_mask()
            else:
                if self.remote: pass
        except RuntimeError as e:
            QMessageBox.critical(self,"Could not mask systemd unit",str(e))
            return

        args=["systemctl"]+(["--user"] if user else [])+[verb]
        if verb=="mask":
            args.append("--now")
        args.append(unit)
        if self.remote:
            if not user: args=self.remote.privileged_prefix()+args
            _,err,rc=self.remote.run(args)
        elif user:
            _,err,rc=run(args)
        else:
            p=subprocess.run(["pkexec"]+args,text=True,capture_output=True)
            _,err,rc=p.stdout,p.stderr,p.returncode
        if rc:
            QMessageBox.warning(self,"systemd mask operation failed",err or f"Exit code {rc}")
            return
        if verb=="unmask":
            try:
                if self.remote: remote_backup_unmask()
                else: local_backup_unmask()
            except RuntimeError as e:
                QMessageBox.warning(self,"Unit restored with warning",str(e))
        t.details["Unit file state"]="masked" if verb=="mask" else "disabled"
        t.enabled=False if verb=="mask" else t.enabled
        if verb=="mask":
            t.status=""
        self.update_buttons()
        index=self.table.currentIndex()
        if index.isValid():
            source_index=self.proxy.mapToSource(index)
            self.model.dataChanged.emit(source_index,source_index)
        self.pending_refresh=True
        QTimer.singleShot(350,self.refresh)
    def create(self):
        w=TaskWizard(self)
        if w.exec()==QDialog.DialogCode.Accepted:
            self.refresh(); QMessageBox.information(self,"Task created","The task configuration was written.")
    def edit(self):
        if not self.current:return
        w=TaskWizard(self, self.current)
        if w.exec()==QDialog.DialogCode.Accepted:
            self.refresh(); QMessageBox.information(self,"Task updated","The task configuration was updated.")
    def logs_for(self,t):
        if t.kind in SYSTEMD_KINDS:
            args=["journalctl"]+(["--user"] if t.kind.startswith("user-") else [])+[
                "-u",t.details.get("Unit",t.name),"-n","150","--no-pager","-o","short-iso"
            ]
            out,err,rc=self.remote.run(args) if self.remote else run(args)
            return out or (err if rc else "No journal entries were found for this unit.")
        if t.command:
            return "This task has not logged through systemd. Run it as a service or inspect its command output at:\n" + (t.location or "the configured source.")
        return "No log source is associated with this item."
    def source_for(self,t):
        if self.remote and t.kind == "cron":
            out,err,rc=self.remote.run(["crontab","-l"])
            return out if rc == 0 else f"# {err or 'No crontab is installed or configured.'}\n"
        if self.remote and t.location:
            try:
                return self.remote.read_text(t.location)
            except RuntimeError as e:
                return f"# {e}\n"
        if t.kind == "cron":
            out,err,rc=run([executable("crontab"),"-l"]) if shutil.which("crontab") else ("","crontab is not installed.",1)
            return out if rc == 0 else f"# {err}\n"
        if t.location:
            try:
                return Path(t.location).read_text(errors="replace")
            except (OSError,UnicodeError):
                pass
        return "\n".join([f"# Source: {t.source}", f"# Command: {t.command}", f"# Schedule: {t.schedule}"])
    def can_edit_source(self,t):
        if self.remote:
            return t.kind in SYSTEMD_KINDS or t.kind == "cron"
        if t.kind == "cron":
            return bool(shutil.which("crontab"))
        if t.kind in SYSTEMD_KINDS:
            return bool(t.location)
        if not t.location: return False
        return Path(t.location).exists() and Path(t.location).is_file()
    def connect_server(self):
        if self.remote:
            self.disconnect_server()
            return
        dialog=SshConnectDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted:
            return
        try:
            session=dialog.session()
        except Exception as e:
            QMessageBox.critical(self,"SSH connection failed",str(e)); return
        connection=ConnectingDialog(self)
        thread=QThread(self); worker=ConnectWorker(session); worker.moveToThread(thread)
        bridge=ConnectionBridge()
        result={"session":None,"rows":[],"error":""}
        def finish(connected,rows,error):
            result.update(session=connected,rows=rows,error=error)
            connection.animation.timer.stop()
            connection.detail.setText("Connection complete." if connected else "Connection stopped.")
            connection.done(QDialog.DialogCode.Accepted if connected and not connection.cancel_requested else QDialog.DialogCode.Rejected)
        def cancel():
            session.cancel()
        thread.started.connect(worker.run)
        worker.finished.connect(bridge.receive)
        bridge.completed.connect(finish,Qt.ConnectionType.QueuedConnection)
        connection.findChild(QDialogButtonBox).rejected.connect(cancel)
        thread.finished.connect(worker.deleteLater)
        thread.start()
        connection.exec()
        if connection.cancel_requested:
            session.cancel()
        thread.quit(); thread.wait(300)
        if thread.isRunning():
            thread.terminate(); thread.wait(300)
        thread.deleteLater()
        if not result["session"]:
            session.close()
            if not connection.cancel_requested:
                QMessageBox.critical(self,"SSH connection failed",result["error"] or "The server did not return task data.")
            return
        if connection.cancel_requested:
            result["session"].close()
            return
        self.remote=result["session"]
        self.current=None; self.tasks=result["rows"]
        self.loaded_categories={
            "all","Crontab","Systemd","Systemd Services","Systemd Timers",
            "Startup & Login","Shell Startup","Desktop Autostart",
            "User Crontab","System Cron","Periodic Cron",
            "User Systemd Services","User Systemd Timers",
        }
        self.root.setText(0,"Task Scheduler (Remote)")
        self.setWindowTitle(APP)
        if self.connect_button:
            self.connect_button.setText("Disconnect From Server")
        self.model.set_rows(result["rows"])
        self.count.setText(f"{len(result['rows'])} items")
        self.table_stack.setCurrentWidget(self.table if result["rows"] else self.empty_state)
        self.filter()
    def disconnect_server(self):
        remote=self.remote
        self.remote=None
        self.pending_refresh=False
        if self.thread is not None:
            try:
                self.thread.requestInterruption()
                if self.thread.isRunning():
                    self.thread.quit()
                    self.thread.wait(300)
            except RuntimeError:
                pass
            self.thread=None
            self.worker=None
        disconnecting=DisconnectingDialog(self)
        disconnecting.show()
        QApplication.processEvents()
        if remote:
            remote.close()
        QApplication.processEvents()
        self.current=None
        self.loaded_categories=set()
        self.root.setText(0,"Task Scheduler (Local)")
        self.setWindowTitle(APP)
        if self.connect_button:
            self.connect_button.setText("Connect to Server...")
        disconnecting.animation.timer.stop()
        disconnecting.close()
        self.tasks=[]
        self.model.set_rows([])
        self.count.setText("0 items")
        self.table_stack.setCurrentWidget(self.empty_state)
    def write_source(self,t,text):
        if t.kind in SYSTEMD_KINDS:
            parsed = parse_unit_text(text)
            required = "Timer" if t.kind in ("timer", "user-timer") else "Service"
            if required not in parsed:
                raise ValueError(f"The source file must contain a [{required}] section.")
        target = None
        if t.kind == "cron":
            _,err,rc=(self.remote.run if self.remote else run)(
                [executable("crontab") if not self.remote else "crontab","-"],text
            )
            if rc: raise RuntimeError(err or "Could not update crontab.")
        elif t.kind in SYSTEMD_KINDS:
            if self.remote:
                unit=t.details.get("Unit",Path(t.location).name)
                target=Path(f"/home/{self.remote.user}/.config/systemd/user")/unit if t.kind.startswith("user-") else Path("/etc/systemd/system")/unit
                if t.kind.startswith("user-"): self.remote.run(["mkdir","-p",str(target.parent)])
                self.remote.write_text(str(target),text,privileged=not t.kind.startswith("user-"))
            else:
                target = writable_unit_path(t)
            if not self.remote and t.kind.startswith("user-"):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            elif not self.remote:
                privileged_write(target,text)
        elif self.remote:
            self.remote.write_text(t.location,text,privileged=t.location.startswith("/etc/"))
        elif t.kind.startswith("user-") or not str(Path(t.location)).startswith("/etc/"):
            Path(t.location).write_text(text)
        else:
            privileged_write(Path(t.location),text)
        if t.kind in SYSTEMD_KINDS:
            ctl=["systemctl","--user"] if t.kind.startswith("user-") else ["systemctl"]
            if self.remote:
                self.remote.run((self.remote.privileged_prefix() if not t.kind.startswith("user-") else [])+ctl+["daemon-reload"])
            else:
                run(ctl+["daemon-reload"])
    def save_selected_config(self):
        if not self.current:return
        try:
            self.write_source(self.current,self.config.toPlainText())
        except Exception as e:
            QMessageBox.critical(self,"Could not save configuration",str(e)); return
        self.refresh()
    def open_advanced_config(self):
        if not self.current:return
        dialog=QDialog(self); dialog.setWindowTitle(f"Advanced Editor — {self.current.name}")
        dialog.resize(900,640); layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel("Edit the complete source file. Changes are written exactly as shown."))
        editor=QPlainTextEdit(self.config.toPlainText()); layout.addWidget(editor)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            try:
                self.write_source(self.current,editor.toPlainText())
            except Exception as e:
                QMessageBox.critical(self,"Could not save configuration",str(e)); return
            self.config.setPlainText(editor.toPlainText())
            self.refresh()
    def open_external_editor(self):
        t=self.current
        if not t:return
        source_path=t.location
        content=self.config.toPlainText()
        if not source_path:
            QMessageBox.warning(self,"No Source File","This item has no editable source file.")
            return
        menu=QMenu(self)
        if self.remote:
            remote_temp=f"/tmp/lts-{t.name.replace('/','_')}.conf"
            _,err,rc=self.remote.run(["sh","-c",f"cat > {shlex.quote(remote_temp)}"],content)
            if rc:
                QMessageBox.critical(self,"Could not Prepare Remote File",err or "Could not create the temporary source file."); return
            source_path=remote_temp

        def host_has(editor_name):
            if self.remote:
                if editor_name=="desktop":
                    _,_,rc=self.remote.run(["sh","-c","command -v xdg-open >/dev/null 2>&1"])
                    return rc==0
                _,_,rc=self.remote.run(["sh","-c",f"command -v {shlex.quote(editor_name)} >/dev/null 2>&1"])
                return rc==0
            if editor_name=="desktop":
                return shutil.which("xdg-open") is not None
            return shutil.which(editor_name) is not None

        def add_editor(label,editor_name):
            action=menu.addAction(label)
            available=host_has(editor_name) if editor_name!="desktop" else True
            action.setEnabled(available)
            if not available:
                action.setToolTip("Not Installed On System")
            action.triggered.connect(lambda _checked=False,e=editor_name:popen_external_editor(e,source_path,t))

        def popen_external_editor(editor_name,path,task):
            if self.remote:
                ssh_args=self.remote.base_args()+["-tt","-o","ControlMaster=no",self.remote.destination]
                if editor_name=="desktop":
                    ssh_command=shlex.join(["xdg-open",path])
                else:
                    target=task.location
                    if target and target.startswith("/"):
                        copy_prefix=self.remote.require_privilege_prefix() if target.startswith("/etc/") else []
                        copy_command=shlex.join(copy_prefix+["cp","-p","--",path,target])
                        copy_command=f"{copy_command}; cp_rc=$?"
                    else:
                        copy_command=f"cp -p -- {shlex.quote(path)} {shlex.quote(target)}; cp_rc=$?"
                    editor_command=shlex.join([editor_name,path])
                    ssh_command=f"{editor_command}; edit_rc=$?; {copy_command}; rm -f -- {shlex.quote(path)}; printf '\\n[Saved with exit code: %s]\\n' \"$cp_rc\"; read -r -p 'Press Enter to close...' _"
                launch=shlex.join(ssh_args+[ssh_command])
                self._launch_terminal(launch,f"Editing {task.name}")
                return
            if editor_name=="desktop":
                subprocess.Popen(["xdg-open",path])
                return
            local_temp=Path(path)
            if not local_temp.exists():
                local_temp.write_text(content)
            self._launch_terminal(shlex.join([editor_name,str(local_temp)]),f"Editing {task.name}")

        add_editor("nano","nano")
        add_editor("vi","vi")
        add_editor("vim","vim")
        add_editor("Desktop Default","desktop")
        menu.exec(self.external_editor.mapToGlobal(self.external_editor.rect().bottomLeft()))
    def open_systemd_special(self):
        dialog=QDialog(self); dialog.setWindowTitle("Systemd Special Operations"); dialog.resize(560,380)
        layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel("<b>Perform a system-level state transition.</b><br>Every operation requires a separate confirmation."))
        actions=[
            ("Daemon Reload","daemon-reload","Reload all systemd unit files and manager configuration."),
            ("Soft Reboot","soft-reboot","Stop userspace and restart without restarting firmware."),
            ("Reboot","reboot","Restart the system."),
            ("Halt","halt","Stop the operating system and halt the computer."),
            ("Power Off","poweroff","Stop the operating system and power off the computer."),
            ("Kexec","kexec","Restart into the kernel loaded by kexec."),
            ("Suspend","suspend","Suspend the system to RAM."),
            ("Hibernate","hibernate","Save system state to disk and power off."),
            ("Hybrid Sleep","hybrid-sleep","Hibernate first, then suspend to RAM."),
        ]
        for label,command,description in actions:
            row=QHBoxLayout(); button=QPushButton(label); button.clicked.connect(
                lambda _checked=False, c=command, l=label: self.run_special(c,l)
            )
            row.addWidget(button,1); row.addWidget(QLabel(description),3); layout.addLayout(row)
        layout.addStretch()
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject); layout.addWidget(close); dialog.exec()
    def _launch_terminal(self,command,title="Terminal"):
        launcher_args=None
        terminal_env=os.environ.get("TERMINAL","").strip()
        if terminal_env:
            terminal_parts=shlex.split(terminal_env)
            terminal_name=terminal_parts[0]
            if shutil.which(terminal_name):
                launcher_args=terminal_parts+["-e","bash","-lc",command]
        candidates=[
            ("xdg-terminal-exec",[ "xdg-terminal-exec","bash","-lc",command]),
            ("x-terminal-emulator",[ "x-terminal-emulator","-e","bash","-lc",command]),
            ("kgx",["kgx","--","bash","-lc",command]),
            ("ptyxis",["ptyxis","--","bash","-lc",command]),
            ("qterminal",["qterminal","-e","bash","-lc",command]),
            ("lxterminal",["lxterminal","-e","bash","-lc",command]),
            ("tilix",["tilix","-e","bash","-lc",command]),
            ("sakura",["sakura","-e","bash","-lc",command]),
            ("terminology",["terminology","-e","bash","-lc",command]),
            ("rio",["rio","-e","bash","-lc",command]),
            ("gnome-terminal",["gnome-terminal","--","bash","-lc",command]),
            ("konsole",["konsole","-e","bash","-lc",command]),
            ("xfce4-terminal",["xfce4-terminal","-e",f"bash -lc {shlex.quote(command)}"]),
            ("mate-terminal",["mate-terminal","-e",f"bash -lc {shlex.quote(command)}"]),
            ("kitty",["kitty","bash","-lc",command]),
            ("alacritty",["alacritty","-e","bash","-lc",command]),
            ("wezterm",["wezterm","start","--","bash","-lc",command]),
            ("foot",["foot","bash","-lc",command]),
            ("xterm",["xterm","-e","bash","-lc",command]),
        ]
        if launcher_args is None:
            for executable_name,args in candidates:
                if shutil.which(executable_name):
                    launcher_args=args
                    break
        if not launcher_args:
            QMessageBox.critical(self,"Terminal unavailable","No supported terminal emulator was found.")
            return
        try:
            subprocess.Popen(launcher_args,start_new_session=True)
        except Exception as e:
            QMessageBox.critical(self,"Could not open terminal",str(e))

    def connect_to_session(self):
        command=None
        if self.remote:
            command=shlex.join(
                self.remote.base_args()+["-tt","-o","ControlMaster=no",self.remote.destination]
            )
        else:
            command=os.environ.get("SHELL","/bin/bash")
            command=shlex.join([command])
        self._launch_terminal(command,"Terminal Session")
    def run_special(self,command,label):
        answer=QMessageBox.warning(
            self,"Confirm "+label,
            f"This will request “{label}” using systemd.\n\nContinue?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:return
        if self.remote:
            _,err,rc=self.remote.run(self.remote.privileged_prefix()+["systemctl",command])
            disconnecting_commands={"soft-reboot","reboot","halt","poweroff","kexec","suspend","hibernate","hybrid-sleep"}
            transport_lost=any(text in err.lower() for text in (
                "connection reset",
                "connection closed",
                "broken pipe",
                "kex_exchange_identification",
                "no route to host",
                "timed out",
                "connection refused",
                "connection lost",
                "closed by remote host",
                "connection to",
                "ssh_exchange_identification",
            ))
            if rc and command in disconnecting_commands and transport_lost:
                rc=0
                err=""
        else:
            result=subprocess.run(["pkexec","systemctl",command],text=True,capture_output=True)
            err,rc=result.stderr,result.returncode
        if rc:
            QMessageBox.critical(self,label+" failed",err.strip() or "The operation was not accepted.")
    def show_help(self):
        dialog=QDialog(self); dialog.setWindowTitle("Linux Task Scheduler Help")
        dialog.resize(900,700); layout=QVBoxLayout(dialog)
        search_row=QHBoxLayout()
        search_label=QLabel("Find:")
        search=QLineEdit(); search.setPlaceholderText("Press Ctrl+F to search the documentation")
        previous=QPushButton("Previous"); next_button=QPushButton("Next")
        search_row.addWidget(search_label); search_row.addWidget(search,1)
        search_row.addWidget(previous); search_row.addWidget(next_button)
        layout.addLayout(search_row)
        text=QTextBrowser(); text.setOpenExternalLinks(True)
        try:
            readme=Path(__file__).resolve().parents[2]/"README.md"
            text.setMarkdown(readme.read_text(errors="replace"))
        except OSError:
            text.setPlainText("Documentation is unavailable.")
        def find_text(backward=False):
            query=search.text()
            if not query:return
            options=QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
            if not text.find(query,options):
                cursor=text.textCursor()
                cursor.movePosition(
                    QTextCursor.MoveOperation.End if backward else QTextCursor.MoveOperation.Start
                )
                text.setTextCursor(cursor)
                text.find(query,options)
        search.returnPressed.connect(find_text)
        search.textChanged.connect(lambda _text: find_text(False))
        next_button.clicked.connect(lambda: find_text(False))
        previous.clicked.connect(lambda: find_text(True))
        shortcut=QShortcut(QKeySequence.StandardKey.Find,dialog)
        shortcut.activated.connect(search.setFocus)
        shortcut.activated.connect(search.selectAll)
        layout.addWidget(text)
        close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject); layout.addWidget(close); dialog.exec()
    def open_file_location(self):
        t=self.current
        if not t:return
        if self.remote:
            QMessageBox.information(self,"Remote file",t.location or "No source file is associated with this item.")
            return
        if t.location:
            target=Path(t.location)
            if target.exists():
                subprocess.Popen(["xdg-open",str(target if target.is_dir() else target.parent)])
            else:
                QMessageBox.information(self,"File location",str(target))
    def run_crontab_now(self):
        t=self.current
        if not t or t.kind not in ("cron","system-cron"):
            return
        command=t.command.strip()
        if not command:
            QMessageBox.warning(self,"Cannot Run Task","This cron entry has no command.")
            return
        shell_command=f"{command}; rc=$?; printf '\\n[Exit code: %s]\\n' \"$rc\""
        if self.remote:
            ssh_args=self.remote.base_args()+["-tt","-o","ControlMaster=no",self.remote.destination]
            quoted=shlex.join(["bash","-lc",shell_command])
            launch_command=shlex.join(ssh_args+[quoted])
        else:
            launch_command=shlex.join(["bash","-lc",shell_command])
        self._launch_terminal(launch_command, "Running Cron Task")

    def delete_crontab(self):
        t=self.current
        if not t or t.kind not in ("cron","system-cron"):
            return
        answer=QMessageBox.question(
            self,"Delete Crontab Entry",
            f"Delete {t.name} from the {'remote' if self.remote else 'local'} schedule?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        raw=t.details.get("Raw entry","")
        if t.kind=="cron":
            if self.remote:
                out,err,rc=self.remote.run(["crontab","-l"])
                if rc: raise RuntimeError(err or "Could not read remote crontab.")
                lines=out.splitlines()
                kept=[]
                for index,line in enumerate(lines):
                    if line.strip()==raw.strip():
                        if index>0 and lines[index-1].strip().startswith(CRON_NAME_PREFIX):
                            if kept and kept[-1].strip().startswith(CRON_NAME_PREFIX):
                                kept.pop()
                        continue
                    kept.append(line)
                content="\n".join(kept).rstrip()+"\n"
                _,err,rc=self.remote.run(["crontab","-"],content)
            else:
                cron=ensure_crontab()
                out,_,rc=run([cron,"-l"])
                if rc: raise RuntimeError("Could not read local crontab.")
                lines=out.splitlines()
                kept=[]
                for index,line in enumerate(lines):
                    if line.strip()==raw.strip():
                        if index>0 and lines[index-1].strip().startswith(CRON_NAME_PREFIX):
                            if kept and kept[-1].strip().startswith(CRON_NAME_PREFIX):
                                kept.pop()
                        continue
                    kept.append(line)
                content="\n".join(kept).rstrip()+"\n"
                _,err,rc=run([cron,"-"],content)
            if rc:
                QMessageBox.critical(self,"Crontab deletion failed",err or "The crontab rejected the change.")
                return
        else:
            path=Path(t.location)
            if self.remote:
                source=self.remote.read_text(str(path))
                content="\n".join(line for line in source.splitlines() if line.strip()!=raw.strip()).rstrip()+"\n"
                try:self.remote.write_text(str(path),content,privileged=True)
                except RuntimeError as e:
                    QMessageBox.critical(self,"Crontab deletion failed",str(e)); return
            else:
                try:
                    source=path.read_text(errors="replace")
                    privileged_write(path,"\n".join(line for line in source.splitlines() if line.strip()!=raw.strip()).rstrip()+"\n")
                except Exception as e:
                    QMessageBox.critical(self,"Crontab deletion failed",str(e)); return
        self.current=None
        self.refresh()
    def delete_systemd_entry(self):
        t=self.current
        if not t or t.kind not in SYSTEMD_KINDS:
            return
        unit=t.details.get("Unit",t.name)
        path=Path(t.location)
        answer=QMessageBox.warning(
            self,"Delete Systemd Entry",
            f"Disable and delete “{unit}”?\n\nThis permanently removes the unit file.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        user=t.kind.startswith("user-")
        ctl=["systemctl","--user"] if user else ["systemctl"]
        if self.remote:
            _,err,rc=self.remote.run((self.remote.privileged_prefix() if not user else [])+ctl+["disable","--now",unit])
            if rc and "not loaded" not in err.lower():
                QMessageBox.critical(self,"Systemd deletion failed",err or "Could not disable the remote unit."); return
            if not (str(path).startswith("/etc/systemd/") or str(path).startswith(f"/home/{self.remote.user}/.config/systemd/")):
                QMessageBox.warning(self,"Protected unit file",f"{path} is a vendor unit and was not deleted. The unit was disabled."); return
            _,err,rc=self.remote.run((self.remote.privileged_prefix() if not user else [])+["rm","-f",str(path)])
            if rc:
                QMessageBox.critical(self,"Systemd deletion failed",err or "Could not remove the remote unit file."); return
        else:
            if user:
                _,err,rc=run(ctl+["disable","--now",unit])
            else:
                result=subprocess.run(["pkexec"]+ctl+["disable","--now",unit],text=True,capture_output=True)
                err,rc=result.stderr.strip(),result.returncode
            if rc and "not loaded" not in err.lower():
                QMessageBox.critical(self,"Systemd deletion failed",err or "Could not disable the unit."); return
            allowed = (str(path).startswith("/etc/systemd/") or str(path).startswith(str(Path.home()/".config/systemd/")))
            if not allowed:
                QMessageBox.warning(self,"Protected unit file",f"{path} is a vendor unit and was not deleted. The unit was disabled."); self.refresh(); return
            if user:
                try:path.unlink()
                except OSError as e:
                    QMessageBox.critical(self,"Systemd deletion failed",str(e)); return
            else:
                result=subprocess.run(["pkexec","rm","-f",str(path)],text=True,capture_output=True)
                if result.returncode:
                    QMessageBox.critical(self,"Systemd deletion failed",result.stderr.strip() or "Could not remove the unit file."); return
            if user: run(ctl+["daemon-reload"])
            else: run(["systemctl","daemon-reload"])
        self.current=None
        self.refresh()
    def closeEvent(self,event):
        self._closing=True
        if getattr(self,"pending_refresh",False):
            self.pending_refresh=False
        if getattr(self,"poller",None):
            self.poller.stop()
        if getattr(self,"action_refresh_timer",None):
            self.action_refresh_timer.stop()
        remote=self.remote
        self.remote=None
        if remote:
            if hasattr(remote,"cancel"):
                remote.cancel()
            if hasattr(remote,"close"):
                remote.close()
        thread=self.thread
        worker=self.worker
        if thread is not None:
            try:
                if worker is not None:
                    try:
                        worker.done.disconnect(self.loaded)
                        worker.done.disconnect(self.thread.quit)
                    except (TypeError,RuntimeError):
                        pass
                try:
                    thread.finished.disconnect(self.refresh_finished)
                except (TypeError,RuntimeError):
                    pass
                if thread.isRunning():
                    thread.requestInterruption()
                    thread.quit()
                    thread.wait(1500)
                    if thread.isRunning():
                        thread.terminate()
                        thread.wait(500)
            except RuntimeError:
                pass
        self.thread=None
        self.worker=None
        if thread is not None and not thread.isRunning():
            try: delete_qobject(thread)
            except RuntimeError: pass
        if worker is not None:
            try: delete_qobject(worker)
            except RuntimeError: pass
        event.accept()

def main():
    app=QApplication(sys.argv)
    app.setApplicationName(APP)
    logo=Path(__file__).with_name("Logo.png")
    if logo.is_file():
        app.setWindowIcon(QIcon(str(logo)))
    w=MainWindow(); w.show(); sys.exit(app.exec())
if __name__=="__main__": main()
