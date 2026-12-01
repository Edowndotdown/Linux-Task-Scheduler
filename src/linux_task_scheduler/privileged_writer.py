import os, sys
from pathlib import Path
allowed=[Path("/etc/systemd/system"),Path("/etc/cron.d"),Path("/etc/cron.hourly"),
         Path("/etc/cron.daily"),Path("/etc/cron.weekly"),Path("/etc/cron.monthly"),
         Path("/usr/lib/systemd/system"),Path("/lib/systemd/system"),
         Path("/usr/local/lib/systemd/system")]
target=Path(sys.argv[1]).resolve()
if not any(target==base or base in target.parents for base in allowed):
    raise SystemExit("Refusing to write outside approved system task directories.")
tmp=target.with_name(target.name+".lts-tmp")
tmp.write_text(sys.stdin.read()); os.chmod(tmp,0o644); os.replace(tmp,target)
