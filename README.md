# Linux Task Scheduler

Linux Task Scheduler is a PySide6 desktop application for inspecting and managing
cron jobs, systemd services and timers, shell startup files, desktop autostart
entries, and remote Linux hosts over SSH.

The interface is organized like a task-management console:

1. A navigation tree on the left
2. A searchable task table in the center
3. A resizable Summary/Configuration pane below it
4. An Actions pane on the right
5. A help button in the lower-left corner
<img width="1919" height="1034" alt="LTS2" src="https://github.com/user-attachments/assets/8b7afd2c-f7c1-493c-8b31-8ff8faa02ab8" />
<img width="1919" height="1034" alt="LTS" src="https://github.com/user-attachments/assets/d8319ab4-7ffd-4c11-bb99-9775ef00ccb4" />
<img width="1919" height="1034" alt="LTS3" src="https://github.com/user-attachments/assets/cdb0c28f-d5b0-4f67-9607-ad55d00f1ef3" />
<img width="1919" height="1035" alt="Cron" src="https://github.com/user-attachments/assets/6480fbd2-b4b7-43e0-8ea0-72ba0c635344" />

## How Linux Task Scheduler Works
<img width="712" height="652" alt="Topology" src="https://github.com/user-attachments/assets/d90332fd-dfd4-4850-bd7d-52f9d1044c8e" />

## Star History

<a href="https://www.star-history.com/?repos=linux-task-scheduler/linux-task-scheduler&type=date&legend=top-left">
  <picture>
    <source
      media="(prefers-color-scheme: dark)"
      srcset="https://api.star-history.com/chart?repos=linux-task-scheduler/linux-task-scheduler&type=date&theme=dark&legend=top-left"
    />
    <source
      media="(prefers-color-scheme: light)"
      srcset="https://api.star-history.com/chart?repos=linux-task-scheduler/linux-task-scheduler&type=date&legend=top-left"
    />
    <img
      alt="Star History Chart"
      src="https://api.star-history.com/chart?repos=linux-task-scheduler/linux-task-scheduler&type=date&legend=top-left"
    />
  </picture>
</a>

## Installation

### Arch Linux

```bash
sudo pacman -S python python-pyside6 openssh cronie polkit
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
linux-task-scheduler
```

### Debian / Ubuntu

```bash
sudo apt install python3 python3-venv python3-pyside6.qtcore python3-pyside6.qtwidgets
sudo apt install openssh-client cron policykit-1
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
linux-task-scheduler
```

### Fedora

```bash
sudo dnf install python3 python3-pyside6 openssh-clients cronie polkit
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
linux-task-scheduler
```

For development directly from the source tree:

```bash
cd /path/to/linux-task-scheduler
PYTHONPATH=src python3 -m linux_task_scheduler.main
```

Python 3.10 or newer and PySide6 6.6 or newer are required. The app is intended
for systemd-based Linux hosts.

## Main window

### Navigation

The navigation tree provides these groups:

- **Crontab** combines user and system crontab/system-cron entries
- **Systemd / Systemd Services** lists system services and timers
- **Startup & Login** lists shell startup and desktop autostart entries
- **Systemd** and **Crontab** are kept simple: user, system, periodic, and timer
  entries are combined instead of split across several confusing categories

The navigation tree says **Task Scheduler (Local)** while managing this computer.
It changes to **Task Scheduler (Remote)** while connected over SSH. The window
title remains **Linux Task Scheduler** and never displays connection credentials.

### Table

The table has these columns:

- **Name**: unit or task name
- **Status**: `Running` for active systemd units, blank for inactive units
- **Trigger / Schedule**: timer, calendar, or cron schedule
- **Startup**: `Enabled`, `Disabled`, or static/dependency state
- **Source**: discovery category
- **User**: named account; system/root entries are intentionally left blank

Systemd service and timer suffixes such as `.service` and `.timer` are omitted
from the Name column for readability.

### Selection and refresh

Rows remain selected during background refreshes whenever the selected task still
exists. A refresh does not reset the selected row or clear its Summary or
Configuration tabs.

Use the **Refresh** action to rediscover units and tasks manually.

### Resizing

The horizontal pane divider resizes the navigation, center table, and Actions pane.
The vertical divider between the table and detail tabs can be dragged upward or
downward to make more room for Summary/Configuration or the table.

The application window has a small 760×480 minimum size for secondary vertical
monitors.

## Search

The search bar supports plain text and field expressions.

Supported fields include:

| Field | Example |
|---|---|
| `name` | `name:sshd` |
| `status` / `state` | `status:running` |
| `startup` / `enabled` | `startup:enabled` |
| `user` / `owner` | `user:root` |
| `source` | `source:systemd` |
| `schedule` / `trigger` | `schedule:daily` |
| `command` | `command:python3` |
| `description` | `description:backup` |
| `kind` | `kind:timer` |
| `path` | `path:/etc/systemd` |

Operators:

- `&&`: all expressions must match
- `||`: at least one expression must match
- `!`: negate an expression
- `()`: group expressions
- `"..."`: quoted multi-word text

Examples:

```text
name:ssh && status:running
name:backup && (user:root || startup:enabled)
!status:running && source:Systemd
"network manager" || kind:timer
```

### Right-click cell filters

Right-click a table cell to prepare or apply a Wireshark-style filter:

- **Selected**: replace the search with this cell's field/value
- **AND Selected**: require the selected field/value
- **AND NOT Selected**: require that the field/value does not match
- **OR Selected**: add the field/value as an alternative
- **OR NOT Selected**: add a negative alternative

Prepare commands fill the search bar without executing it, so the expression can
be inspected or combined manually. Apply commands execute the resulting search
immediately.

## Creating tasks

Choose **Create Task** from the Actions pane, select the task type, configure it,
and review the generated result.

Editing an existing task starts directly on the configuration page instead of
making the user return through the Create Task selector.

### Cron permitted-hours calendar

The crontab editor provides a 7-day × 24-hour checkbox matrix.

- Left-click and drag across cells to select a range
- Left-click a day heading to toggle that entire row
- Left-click an hour heading to toggle that entire column
- Click the blank header at the top-left corner to select or deselect every permitted-hours cell
- Use **Select All / Deselect All** below the hour grid to toggle every permitted-hours checkbox
- Choose months above the grid; all twelve months are selected by default
- Use **Select All** beside the month checkboxes to select every month
- Set the minute within each selected hour
- Open **Advanced schedule** for a direct cron expression

The matrix uses five-field cron syntax. Multiple permitted-hour groups can be
generated separately.

Example:

```text
0 8-18 * * 1-5
```

This means minute 0, hours 8 through 18, every day of the month and month, Monday
through Friday.

### System Cron and Periodic Cron

System cron entries are written under `/etc/cron.d` and contain an account field.
Periodic tasks are installed as executable scripts under `/etc/cron.hourly`,
`/etc/cron.daily`, `/etc/cron.weekly`, or `/etc/cron.monthly`.

System changes use Polkit authorization.

Created cron entries store their display name in a `# LTS Name: ...` comment
immediately above the schedule. Discovery reads this comment, so refreshes and
edits preserve the custom name instead of replacing it with `line N`.

### Delete Crontab Entry

Select a crontab row and choose **Delete Crontab Entry**. The app asks for
confirmation and removes only the matching selected entry. The table refreshes
while preserving the remaining selection context where possible.

## Systemd tasks

### Service presets

Creating or editing a systemd service starts with a **Service preset**:

- **Custom**: keep manually selected values
- **Start a program at boot**: simple service, network dependency, restart on failure
- **Run once at boot**: one-shot process enabled for normal boot
- **Network daemon**: waits for networking and restarts on failure
- **User application**: simple user-level service for `default.target`

Preset values remain editable.

Basic new services generate a minimal unit with only a description, chosen service
type, executable, and install target. Untouched defaults such as `Nice=0`,
`UMask=0022`, `RestartSec=100ms`, private temporary directories, and kill/output
settings are omitted. Advanced values appear only when a user changes or explicitly
selects them.

### Unit tab

Common Unit settings include:

- **After**: starts this unit after the named units, but does not pull them in
- **Wants**: starts associated units without making their failure fatal
- **Requires**: starts associated units and fails this unit if they fail
- **ConditionPathExists**: starts only if the configured path exists

Preset choices explain network targets and common local/remote filesystem targets.

### Process tab

Every field has a `?` help button.

#### Service Type

| Value | Meaning |
|---|---|
| `simple` | Main process is the first process; readiness is immediate |
| `exec` | Similar to simple; wait until the executable has started |
| `forking` | Daemon forks and the parent exits |
| `oneshot` | Run once and remain inactive after success |
| `notify` | Wait for readiness notification from the process |
| `idle` | Delay until other startup jobs finish |
| `dbus` | Wait for acquisition of the configured D-Bus name |

#### Restart policy

| Value | Meaning |
|---|---|
| `no` | Never restart |
| `always` | Restart after every exit |
| `on-success` | Restart after successful exit |
| `on-failure` | Restart after non-success, timeout, or signal |
| `on-abnormal` | Restart after abnormal signal/timeout/watchdog stop |
| `on-abort` | Restart after abort signal or timeout |
| `on-watchdog` | Restart after watchdog failure |

#### Other process controls

- **ExecStartPre**: command before the main process
- **ExecStartPost**: command after systemd considers startup complete
- **WorkingDirectory**: process working directory
- **Environment**: one `KEY=value` assignment per line
- **EnvironmentFile**: file containing environment assignments
- **RestartSec**: delay before restart
- **TimeoutStartSec**: maximum startup duration
- **TimeoutStopSec**: maximum shutdown duration
- **KillMode**: stop the main process, child processes, or neither
- **SuccessExitStatus**: exit codes to treat as successful
- **StandardOutput**: where stdout is sent
- **StandardError**: where stderr is sent
- **SyslogIdentifier**: journal identifier

Mouse wheel events over dropdowns do not change the selection. Scroll while the
pointer is over the surrounding page or scroll area instead.

### Security tab

The security tab exposes:

- Run account and group
- Scheduling priority
- UMask
- Open-file limit
- Private temporary directories
- ProtectSystem
- ProtectHome
- NoNewPrivileges

These settings are optional and use help text to explain tradeoffs.

### Install tab

Common targets:

- `multi-user.target`: normal server boot
- `graphical.target`: graphical login systems
- `default.target`: default user target
- `timers.target`: timer activation

Systemd also exposes required-by and alias settings.

## Summary and Configuration tabs

The **Summary** tab shows:

- Name and source
- Current active state
- Startup state
- Account
- Description
- Schedule or trigger
- Command
- Source location
- Recent journal output for systemd services and timers

The **Configuration** tab shows the complete discovered source file. It can be
edited and saved using **Save Configuration**.

**Open in External Editor** provides nano, vi, vim, and the desktop default
editor. Editors missing from the active local or remote system are disabled and
show **Not Installed On System** on hover.

Use **Advanced Editor** for a larger full-file editor. The normal Save and Advanced
editor paths are intentionally the same source-write path.

Guided systemd edits preserve unknown directives found in complex vendor unit
files. Advanced editing writes the complete source exactly as entered.

When editing an existing systemd unit, choose one write target:

- **Create/edit drop-in override**: recommended for vendor/package units; writes
  changes to `unit.d/override.conf` without replacing the package file.
- **Edit core unit file**: writes the actual discovered unit file, including
  vendor locations when explicitly selected. A confirmation warns before this
  write, and Advanced mode displays the complete source before saving.

## Actions

Available actions include:

- **Connect to Server** / **Disconnect From Server**
- **Create Task**
- **Refresh**
- **Start**
- **Stop**
- **Restart**
- **Reload**
- **Enable**
- **Disable**
- **Mask / Unmask**
- **Edit**
- **Delete Crontab Entry**
- **Delete Systemd Entry**
- **Open File Location**

For cron entries, **Run Now** opens a terminal and executes the exact cron
command immediately, with live stdout/stderr and an exit-code summary. Remote
cron commands execute inside the active SSH session.

### Systemd state controls

Start, Stop, Enable, and Disable act on the selected systemd unit.

The table updates immediately after a successful system action, while a background
refresh verifies the actual system state. `Stop` clears the Status column;
`Start` shows `Running`; enable/disable updates Startup.

**Restart** stops and starts the selected systemd service again. **Reload** asks
the running service to reload its configuration through its systemd ExecReload
setting and is enabled only while the service is running.

**Delete Systemd Entry** disables the selected unit and removes a user unit or a
unit under `/etc/systemd`. Vendor unit files under `/usr/lib/systemd` or
`/lib/systemd` are protected: the unit can be disabled, but its package-owned file
is not removed.

**Mask** makes the selected systemd unit unavailable even to dependencies. The
button changes to **Unmask** for an already-masked unit so it can be restored
without manually editing symlinks or unit files.

## Systemd Special

The lower-right **Systemd Special** action opens a confirmed system operation
dialog.

Operations include:

- **Daemon Reload**: reload unit files and systemd manager configuration
- **Soft Reboot**: restart userspace without firmware restart
- **Reboot**: restart the system
- **Halt**: stop the operating system and halt
- **Power Off**: stop and remove power
- **Kexec**: reboot into a kernel loaded by kexec
- **Suspend**: suspend to RAM
- **Hibernate**: save state to disk and power off
- **Hybrid Sleep**: suspend and hibernate

Destructive operations always ask for confirmation. Local operations use Polkit;
remote operations require passwordless `sudo` for the connected account.

**Remote support:** Systemd Special includes the same operations when connected
over SSH. Daemon reload, soft reboot, reboot, halt, power off, kexec, suspend,
hibernate, and hybrid sleep are sent to the connected server, and require the
remote account's sudo policy.

### Connect to Session

The **Connect to Session** action under Systemd Special opens a separate
terminal:

- Locally, it opens a terminal on the computer running the app.
- Remotely, it opens an interactive SSH session to the currently connected server
  through the existing SSH ControlMaster.
- The session uses the connection's key or already-established authentication.
- Closing the separate terminal does not disconnect the app or close the ControlMaster.

## SSH remote management

Choose **Connect to Server**.

Enter:

- SSH host
- Account name
- Optional SSH port
- Optional private key path
- Optional password

The password is used once to establish an SSH ControlMaster session and is cleared
after connection. Password and private-key authentication are supported through
OpenSSH.

Key example:

```text
Host: server.example.com
User: joe
Port: 22
Private key: ~/.ssh/id_ed25519
```

Password example:

```text
Host: 10.10.10.1
User: root
Port: 22
Password: enter interactively
```

While connected:

- The window title remains **Linux Task Scheduler** and does not expose host/user data
- The navigation title becomes **Task Scheduler (Remote)**
- Unit discovery runs through SSH
- Journals are read with `journalctl`
- Unit actions run through SSH
- Crontab and system cron entries are discovered
- System unit writes use `sudo -n`
- User unit writes use the remote user's home directory

Remote management requires SSH access and either key/password authentication.
Privileged operations use the remote account's elevation path:

- Root SSH sessions run direct privileged commands without `sudo`.
- Non-root SSH sessions use passwordless `sudo -n` when `sudo` is installed.
- Non-root sessions without `sudo` receive a clear elevation error instead of
  attempting a nonexistent `sudo` command.

For servers that use sudo:

```bash
sudo visudo
```

The account can be configured with narrowly scoped systemctl and service-file
commands. A broad `ALL=(ALL) NOPASSWD: ALL` rule is valid but is not recommended.

The app replaces the connection action with **Disconnect From Server** once
connected. Closing the app closes the SSH ControlMaster before waiting for
background discovery to finish.

Connecting displays an application-modal SSH progress animation using the active
operating-system palette, with a continuously looping progress block and dotted
tick track. The main window is locked while connecting and refreshing. Cancel
stops the SSH process and returns the app to its previous local or remote state.

## Help viewer

The `?` button in the lower-left opens the README as rendered rich text rather
than plain Markdown. Press **Ctrl+F**, type a phrase, and use Enter/Next/Previous
to navigate matches.

## Startup & Login

The **Startup & Login** group includes:

- Shell startup files
- Desktop autostart entries

Select one of these rows and use **Open File Location** to open its parent directory
or source location in the desktop file manager.

## Privileges and security

- Local system unit writes use Polkit
- Local system cron writes use Polkit
- Remote system unit writes use `sudo -n`
- Remote system cron writes use `sudo -n`
- User systemd units stay in `~/.config/systemd/user`
- SSH private keys are not copied or rewritten
- SSH passwords are not persisted
- Advanced source edits are explicit and display an Save/Cancel dialog

## Troubleshooting

### A service appears stopped after stopping it

The Stop action updates the row immediately and then performs a short verification
refresh. If it remains stopped but later changes state, use Refresh.

### Crontab creation reports no result

Make sure `crontab` or the distribution cron package is installed. The app attempts
to install and start cron through Polkit for supported package managers:

- Arch Linux: `cronie`
- Debian/Ubuntu: `cron`
- Fedora/RHEL: `cronie`

After writing, the app reads the crontab back and reports an error if the entry was
not retained.

### SSH password prompt and closure

Password authentication uses OpenSSH askpass. If the connection cannot start,
verify SSH connectivity from a terminal:

```bash
ssh -p 22 user@host
```

The SSH ControlMaster is closed before application shutdown. If discovery is still
running, the app stops the discovery thread before closing the window.

### Remote sudo operation fails

Configure passwordless sudo or use an account that already has sudo access.
Password authentication is for SSH login only; remote privileged commands require
the server's sudo policy. A root SSH account does not need sudo.

### QThread shutdown warning

Shutdown waits briefly for discovery to finish and closes SSH sessions before thread
shutdown. The application does not leave a refresh timer running after close.

## Loading and disconnect states

Loading and empty-table text use the operating-system window-text palette, so they
remain readable in light and dark themes. A category shows Loading only on its
first discovery; later refreshes keep the existing table visible.

Disconnecting shows a red marqueed progress animation while the SSH ControlMaster
is closed. It is separate from the blue connecting animation and no longer changes
the app title or SSH details in the title bar.

## Development

Run syntax checks:

```bash
python3 -m py_compile src/linux_task_scheduler/main.py
```

Run the app:

```bash
PYTHONPATH=src python3 -m linux_task_scheduler.main
```

## Build and compile

Create an isolated build environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip setuptools wheel build
python3 -m pip install -e .
python3 -m py_compile src/linux_task_scheduler/*.py
```

Run the source checkout:

```bash
linux-task-scheduler
# or:
python3 -m linux_task_scheduler
```

Build distributable wheel and source archives:

```bash
python3 -m build
```

Outputs are written to `dist/`. Install a wheel:

```bash
python3 -m pip install dist/linux_task_scheduler-1.0.0-py3-none-any.whl
```

The wheel contains `Logo.png`. Install desktop integration:

```bash
mkdir -p ~/.local/share/applications ~/.local/share/icons/hicolor/256x256/apps
cp linux-task-scheduler.desktop ~/.local/share/applications/
cp src/linux_task_scheduler/Logo.png ~/.local/share/icons/hicolor/256x256/apps/linux-task-scheduler.png
gtk-update-icon-cache ~/.local/share/icons/hicolor/256x256 2>/dev/null || true
```

## Release verification

Before publishing:

```bash
python3 -m pip check
python3 -m py_compile src/linux_task_scheduler/*.py
python3 -m build
python3 -m pip install --force-reinstall dist/*.whl
linux-task-scheduler
```

Verify:

- The app window and taskbar icon use `Logo.png`.
- Right-click table cells prepare and apply Wireshark-style filters.
- Cron and systemd discovery finish without tracebacks.
- Create/edit actions show clear success or authorization errors.
- SSH password/key connection, refresh, cancellation, and disconnect work.
- Local and remote privilege paths operate only in approved locations.
- Desktop integration opens the app without a terminal.

## Runtime dependencies

- Python 3.10+
- PySide6 6.6+
- OpenSSH client for remote management
- Polkit and `pkexec` for local privileged writes
- `systemctl`, `journalctl`, and `crontab` where applicable

## Security

- The application does not persist SSH passwords or private key contents.
- SSH private keys are passed to OpenSSH by path.
- Local privileged writes are limited to approved systemd and cron directories.
- Remote privileged writes use direct commands as root or passwordless `sudo -n`
  for non-root accounts; the app does not add sudo rules.
- Advanced source editing writes full file contents only after explicit Save.
- System operations and unit deletion require confirmation.

## MIT License

Copyright (c) 2026 Edowndotdown

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
