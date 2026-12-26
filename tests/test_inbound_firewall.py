#!/usr/bin/env python3
"""The inbound wall (lib/loam_deploy.py, "The inbound wall"), rendered and run.

What earns a case here:

  - the script lets in established traffic first (a running SSH session
    survives), then SSH (22, sshd -T, ss, and verified active/enabled/
    target-wanted ssh.socket/sshd.socket TCP listeners), 80 and 443 and
    the owner's `firewall.open`, and ends by dropping everything else;
    the unit raises it before the network;
  - stubbed runs (and a private systemd manager when available) verify
    socket-only ports at boot and runtime, reject disabled/unrelated/
    loopback/Unix/Datagram entries, handle both IPv4 and IPv6, and fall
    back cleanly when systemctl is missing, failing or hanging;
  - run for real in a throwaway network namespace (needs `sudo -n`; skipped
    without it): it builds one chain and one jump, appended last in INPUT,
    for IPv4 and IPv6, and running it again leaves exactly one of each;
  - it stands aside where the server already has a firewall (ufw active, or
    an INPUT policy of DROP), taking its own chain out, and
    `firewall.manage = false` takes it out too;
  - a bad `firewall.open` entry is refused, naming it.

Run: python3 tests/test_inbound_firewall.py
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import loam_deploy as dep  # noqa: E402

try:
    from private_systemd import PrivateManager, Unavailable as PrivateManagerUnavailable
except ImportError:
    PrivateManager = None  # type: ignore[assignment]
    PrivateManagerUnavailable = RuntimeError  # type: ignore[assignment]

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:62}{'  | ' + detail if detail else ''}")


real_get = dep.lc.get
conf: dict = {}
dep.lc.get = lambda key, default=None: conf.get(key, real_get(key, default))
try:
    script = dep.inbound_firewall_script()
    unit = dep.inbound_firewall_unit()
    refresh_unit = dep.inbound_firewall_refresh_unit()
    refresh_timer = dep.inbound_firewall_refresh_timer()
    lines = script.splitlines()

    def at(text: str) -> int:
        return next((i for i, x in enumerate(lines) if text in x), -1)

    check("render: established accepted before any port rule",
          0 < at("--ctstate ESTABLISHED,RELATED -j ACCEPT") < at("--dport \"$P\" -j ACCEPT"))
    check("render: the chain ends by dropping", at('$T -A "$C" -j DROP') > at('--dport "$P"'))
    check("render: 80 and 443 TCP, 443 UDP", 'TCP="80 443"' in script and 'UDP="443"' in script)
    check("render: sshd's own ports read at run time, 22 always",
          "sshd -T" in script and "echo 22" in script)
    check("render: SSH socket units read with timeout and Triggers check",
          "ssh.socket" in script and "sshd.socket" in script
          and "Triggers" in script and "timeout" in script)
    check("render: appended last in INPUT, never inserted",
          "$T -A INPUT -j $CHAIN" in script and "-I INPUT" not in script)
    check("render: stands aside for ufw, firewalld and a DROP policy",
          "ufw status" in script and "firewalld" in script and "-P INPUT DROP" in script)
    res = subprocess.run(["sh", "-n"], input=script, capture_output=True, text=True)
    check("render: sh -n accepts it", res.returncode == 0, res.stderr.strip()[:80])
    check("unit: oneshot before the network, runs the script, wanted at boot",
          "Type=oneshot" in unit and "Before=network-pre.target" in unit
          and f"ExecStart={dep.INBOUND_FIREWALL_SCRIPT}" in unit
          and "WantedBy=multi-user.target" in unit)
    check("refresh unit: oneshot, runs refresh, quiet via LogLevelMax=notice",
          "Type=oneshot" in refresh_unit
          and f"ExecStart={dep.INBOUND_FIREWALL_SCRIPT} refresh" in refresh_unit
          and "SyslogLevel=notice" in refresh_unit
          and "LogLevelMax=notice" in refresh_unit
          and f"ConditionPathExists={dep.INBOUND_FIREWALL_SCRIPT}" in refresh_unit)
    check("refresh timer: minute cadence, wanted by timers.target",
          "OnActiveSec=1min" in refresh_timer
          and "OnUnitInactiveSec=1min" in refresh_timer
          and "WantedBy=timers.target" in refresh_timer)
    check("generated() carries script, boot unit, refresh unit and timer; script executable",
          dep.INBOUND_FIREWALL_SCRIPT in dep.generated()
          and dep.INBOUND_FIREWALL_UNIT in dep.generated()
          and dep.INBOUND_REFRESH_UNIT in dep.generated()
          and dep.INBOUND_REFRESH_TIMER in dep.generated()
          and dep.MODES.get(dep.INBOUND_FIREWALL_SCRIPT) == 0o755)

    conf["firewall.open"] = ["22000/tcp", "21027/udp", 8443]
    s2 = dep.inbound_firewall_script()
    check("firewall.open: added to the right protocol",
          'TCP="80 443 8443 22000"' in s2 and 'UDP="443 21027"' in s2)
    conf["firewall.open"] = ["22000/sctp"]
    try:
        dep.inbound_firewall_script()
        check("firewall.open: a bad entry is refused", False, "rendered")
    except dep.DeployError as exc:
        check("firewall.open: a bad entry is refused, naming it", "22000/sctp" in str(exc))
    conf.pop("firewall.open")
    conf["firewall.manage"] = False
    check("firewall.manage = false renders MANAGE=no", "MANAGE=no" in dep.inbound_firewall_script())
    conf.pop("firewall.manage")

    check("words: guarded by Loam", dep.inbound_wall_words("inbound: IPv4:loam IPv6:loam")
          .startswith("Inbound firewall on: only SSH, 80 and 443"))
    check("words: another firewall", "(ufw)" in dep.inbound_wall_words("inbound: IPv4:ufw IPv6:ufw"))
    check("words: open is said as NOT on", "NOT on" in dep.inbound_wall_words("inbound: IPv4:open IPv6:loam"))

    # -- stubbed-command runs of the generated shell (no sudo needed) --------
    def show_block(
        unit_id: str,
        *,
        load: str = "loaded",
        active: str = "active",
        unit_file: str = "enabled",
        triggers: str = "ssh.service",
        wanted: str = "sockets.target",
        required: str = "",
        upheld: str = "",
        bind_dev: str = "",
        listens: tuple[str, ...] = (),
    ) -> str:
        out = [
            f"Id={unit_id}",
            f"LoadState={load}",
            f"ActiveState={active}",
            f"UnitFileState={unit_file}",
            f"Triggers={triggers}",
            f"WantedBy={wanted}",
            f"RequiredBy={required}",
            f"UpheldBy={upheld}",
            f"BindToDevice={bind_dev}",
            *(f"Listen={x}" for x in listens),
        ]
        return "\n".join(out) + "\n"

    not_found_sshd = show_block(
        "sshd.socket", load="not-found", active="inactive", unit_file="",
        triggers="", wanted="",
    )

    def write_fake_proc(
        proc_root: Path,
        entries: dict[int, tuple[int, int, bytes, str]],
    ) -> None:
        """Populate a fake /proc tree: pid -> (euid, ppid, cmdline_bytes, comm)."""
        proc_root.mkdir(parents=True, exist_ok=True)
        for pid, (euid, ppid, cmdline, comm) in entries.items():
            pdir = proc_root / str(pid)
            pdir.mkdir(exist_ok=True)
            (pdir / "status").write_text(
                f"Name:\t{comm}\nPPid:\t{ppid}\nUid:\t{euid}\t{euid}\t{euid}\t{euid}\n"
            )
            (pdir / "cmdline").write_bytes(cmdline)
            (pdir / "comm").write_text(f"{comm}\n")

    DEFAULT_DAEMON_PROC = {
        500: (0, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),
        600: (0, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),
    }

    def run_stubbed(
        *,
        systemctl_body: str | None = "#!/bin/sh\nexit 3\n",
        sshd_out: str = "port 22\n",
        ss_out: str = "",
        ufw_out: str = "Status: inactive\n",
        proc_entries: dict[int, tuple[int, int, bytes, str]] | None = DEFAULT_DAEMON_PROC,
        script_text: str = script,
        timeout_s: float = 20.0,
    ) -> tuple[subprocess.CompletedProcess, dict[str, set[int]], dict[str, set[int]], float]:
        tmp = Path(tempfile.mkdtemp(prefix="inbound-fw-stub-"))
        try:
            fake = tmp / "bin"
            fake.mkdir()
            fake_proc = tmp / "proc"
            fake_proc.mkdir()
            if proc_entries:
                write_fake_proc(fake_proc, proc_entries)
            log = tmp / "fw.log"
            for fam in ("iptables", "ip6tables"):
                (fake / fam).write_text(
                    "#!/bin/sh\n"
                    f"echo \"{fam} $*\" >> \"{log}\"\n"
                    'case " $* " in\n'
                    '  *" -S INPUT "*) echo "-P INPUT ACCEPT"; exit 0 ;;\n'
                    '  *" -C INPUT -j "*) exit 1 ;;\n'
                    "esac\n"
                    "exit 0\n"
                )
            (fake / "ufw").write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(ufw_out)}\n")
            (fake / "sshd").write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(sshd_out)}\n")
            (fake / "ss").write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(ss_out)}\n")
            if systemctl_body is not None:
                (fake / "systemctl").write_text(systemctl_body)
            for f in fake.iterdir():
                f.chmod(0o755)
            sh = tmp / "firewall.sh"
            sh.write_text(script_text)
            sh.chmod(0o755)

            if systemctl_body is None:
                # Build a PATH that genuinely lacks `systemctl`.
                for tool in ("sh", "awk", "grep", "sort", "timeout", "cat"):
                    found = shutil.which(tool)
                    if found and not (fake / tool).exists():
                        (fake / tool).symlink_to(found)
                run_path = str(fake)
            else:
                run_path = f"{fake}:/usr/sbin:/usr/bin:/sbin:/bin"

            t0 = time.monotonic()
            try:
                res = subprocess.run(
                    [str(sh)],
                    env={"PATH": run_path, "LOAM_PROC_DIR": str(fake_proc)},
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired as exc:
                res = subprocess.CompletedProcess(
                    [str(sh)], -1, exc.stdout or "", f"timed out after {timeout_s}s"
                )
            elapsed = time.monotonic() - t0
            tcp_ports: dict[str, set[int]] = {"iptables": set(), "ip6tables": set()}
            udp_ports: dict[str, set[int]] = {"iptables": set(), "ip6tables": set()}
            if log.exists():
                for line in log.read_text().splitlines():
                    parts = line.split()
                    if len(parts) >= 10 and parts[3] == "-A" and parts[4] == dep.INBOUND_CHAIN and parts[-1] == "ACCEPT":
                        if "--sport" in parts:
                            continue
                        fam = parts[0]
                        if "-p" in parts and "--dport" in parts:
                            proto = parts[parts.index("-p") + 1]
                            dport = int(parts[parts.index("--dport") + 1])
                            if proto == "tcp":
                                tcp_ports[fam].add(dport)
                            elif proto == "udp":
                                udp_ports[fam].add(dport)
            return res, tcp_ports, udp_ports, elapsed
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def systemctl_show_stub(payload: str, *, rc: int = 0, firewalld_active: bool = False) -> str:
        fw_rc = 0 if firewalld_active else 3
        return (
            "#!/bin/sh\n"
            f'if [ "${{1:-}}" = "is-active" ]; then exit {fw_rc}; fi\n'
            'if [ "${1:-}" = "show" ]; then\n'
            "  cat <<'__LOAM_EOF__'\n"
            f"{payload}"
            "__LOAM_EOF__\n"
            f"  exit {rc}\n"
            "fi\n"
            "exit 3\n"
        )

    # 1. Socket-only port (active, sshd_config untouched, ss shows systemd not sshd).
    sock_active = show_block(
        "ssh.socket", active="active", unit_file="enabled",
        listens=("[::]:2222 (Stream)",),
    ) + "\n" + not_found_sshd
    res, tcp_p, udp_p, _ = run_stubbed(
        systemctl_body=systemctl_show_stub(sock_active),
        sshd_out="port 22\n",
        ss_out='LISTEN 0 4096 *:2222 *:* users:(("systemd",pid=1,fd=64))\n',
    )
    check("stub: socket-only port (active) opened in IPv4 and IPv6",
          res.returncode == 0
          and {22, 2222, 80, 443} == tcp_p["iptables"] == tcp_p["ip6tables"]
          and udp_p["iptables"] == udp_p["ip6tables"] == {443},
          f"rc={res.returncode} v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 2. Socket enabled (permanent, runtime, static/generated-wanted) but NOT active (boot case).
    boot_enabled = show_block(
        "ssh.socket", active="inactive", unit_file="enabled",
        listens=("[::]:2222 (Stream)",),
    ) + "\n" + not_found_sshd
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(boot_enabled))
    check("stub: enabled but inactive ssh.socket opened at boot (IPv4 & IPv6)",
          res.returncode == 0 and 2222 in tcp_p["iptables"] and 2222 in tcp_p["ip6tables"],
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    boot_runtime = show_block(
        "ssh.socket", active="inactive", unit_file="enabled-runtime", wanted="",
        listens=("[::]:2223 (Stream)",),
    ) + "\n" + show_block(
        "sshd.socket", active="inactive", unit_file="enabled", triggers="sshd.service",
        listens=("[::]:2224 (Stream)",),
    )
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(boot_runtime))
    check("stub: enabled-runtime ssh.socket and enabled sshd.socket opened",
          res.returncode == 0
          and {2223, 2224}.issubset(tcp_p["iptables"])
          and {2223, 2224}.issubset(tcp_p["ip6tables"]),
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    boot_static_gen = show_block(
        "ssh.socket", active="inactive", unit_file="static", wanted="sockets.target",
        listens=("[::]:2225 (Stream)",),
    ) + "\n" + show_block(
        "sshd.socket", active="inactive", unit_file="generated", triggers="sshd.service",
        wanted="", required="sockets.target",
        listens=("[::]:2226 (Stream)",),
    )
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(boot_static_gen))
    check("stub: static/generated SSH sockets pulled by target opened",
          res.returncode == 0
          and {2225, 2226}.issubset(tcp_p["iptables"])
          and {2225, 2226}.issubset(tcp_p["ip6tables"]),
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # Disabled but currently active (manual `systemctl start ssh.socket`).
    manual_active = show_block(
        "ssh.socket", active="active", unit_file="disabled", wanted="",
        listens=("[::]:2227 (Stream)",),
    ) + "\n" + not_found_sshd
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(manual_active))
    check("stub: disabled but active ssh.socket opened",
          res.returncode == 0 and 2227 in tcp_p["iptables"] and 2227 in tcp_p["ip6tables"],
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 3. Disabled and inactive / unwired static / masked / indirect open nothing.
    disabled_payload = "\n".join([
        show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                   listens=("[::]:2231 (Stream)",)),
        show_block("sshd.socket", active="inactive", unit_file="static", wanted="",
                   triggers="sshd.service", listens=("[::]:2232 (Stream)",)),
    ])
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(disabled_payload))
    check("stub: disabled & inactive and unwired static sockets open nothing",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443},
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    masked_indirect = "\n".join([
        show_block("ssh.socket", load="masked", active="inactive", unit_file="masked",
                   triggers="", wanted="", listens=("[::]:2233 (Stream)",)),
        show_block("sshd.socket", active="inactive", unit_file="indirect", wanted="",
                   triggers="sshd.service", listens=("[::]:2234 (Stream)",)),
    ])
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(masked_indirect))
    check("stub: masked and indirect inactive sockets open nothing",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443},
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 4. Unrelated socket and wrong/mixed/empty Triggers open nothing.
    bad_units = "\n".join([
        show_block("cockpit.socket", active="active", unit_file="enabled",
                   triggers="ssh.service", listens=("[::]:2241 (Stream)",)),
        show_block("ssh.socket", active="active", unit_file="enabled",
                   triggers="evil.service", listens=("[::]:2242 (Stream)",)),
        show_block("ssh.socket", active="active", unit_file="enabled",
                   triggers="ssh.service evil.service", listens=("[::]:2243 (Stream)",)),
        show_block("sshd.socket", active="active", unit_file="enabled",
                   triggers="", listens=("[::]:2244 (Stream)",)),
    ])
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(bad_units))
    check("stub: unrelated socket and non-SSH/empty Triggers open nothing",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443},
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 5. Loopback-only, Unix-socket, vsock, non-Stream, BindToDevice=lo open nothing.
    local_only = "\n".join([
        show_block(
            "ssh.socket", active="active", unit_file="enabled",
            listens=(
                "127.0.0.1:2251 (Stream)",
                "127.0.0.53:2252 (Stream)",
                "[::1]:2253 (Stream)",
                "[0:0:0:0:0:0:0:1]:2254 (Stream)",
                "[::ffff:127.0.0.1]:2255 (Stream)",
                "[::ffff:7f00:1]:2256 (Stream)",
                "/run/ssh.sock (Stream)",
                "@ssh-abstract (Stream)",
                "vsock::2257 (Stream)",
                "[::]:2258 (Datagram)",
                "[fe80::1%lo]:2259 (Stream)",
                "192.0.2.1%lo:2260 (Stream)",
            ),
        ),
        show_block(
            "sshd.socket", active="active", unit_file="enabled",
            triggers="sshd.service", bind_dev="lo",
            listens=("[::]:2261 (Stream)",),
        ),
    ])
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(local_only))
    check("stub: loopback, Unix, vsock, Datagram and BindToDevice=lo open nothing",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443},
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 6. Both address families: IPv4 and IPv6 endpoints opened on iptables & ip6tables.
    both_fam = show_block(
        "ssh.socket", active="inactive", unit_file="enabled",
        listens=(
            "0.0.0.0:2262 (Stream)",
            "192.0.2.10:2263 (Stream)",
            "[::]:2264 (Stream)",
            "[2001:db8::1]:2265 (Stream)",
            "[::ffff:192.0.2.10]:2266 (Stream)",
            "[fe80::1%eth0]:2267 (Stream)",
            "127.0.0.1:2268 (Stream)",
        ),
    ) + "\n" + not_found_sshd
    res, tcp_p, _, _ = run_stubbed(systemctl_body=systemctl_show_stub(both_fam))
    want_both = {22, 80, 443, 2262, 2263, 2264, 2265, 2266, 2267}
    check("stub: IPv4 and IPv6 Listen entries open ports on both families (not loopback)",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == want_both,
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # 7. systemctl missing, failing, and hanging: fallback preserves 22 + sshd -T + ss.
    ss_sshd = 'LISTEN 0 128 0.0.0.0:2271 0.0.0.0:* users:(("sshd",pid=500,fd=3))\n'
    res, tcp_p, _, _ = run_stubbed(systemctl_body=None, sshd_out="port 2270\n", ss_out=ss_sshd)
    check("stub: systemctl missing still applies firewall with 22, sshd -T, ss",
          res.returncode == 0
          and "IPv4:loam IPv6:loam" in res.stdout
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2270, 2271},
          f"rc={res.returncode} out={res.stdout.strip()} v4={tcp_p['iptables']}")

    fail_payload = show_block(
        "ssh.socket", active="active", unit_file="enabled",
        listens=("[::]:2272 (Stream)",),
    )
    res, tcp_p, _, _ = run_stubbed(
        systemctl_body=systemctl_show_stub(fail_payload, rc=1),
        sshd_out="port 2270\n", ss_out=ss_sshd,
    )
    check("stub: systemctl failing still applies firewall and ignores failed stdout",
          res.returncode == 0
          and "IPv4:loam IPv6:loam" in res.stdout
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2270, 2271},
          f"rc={res.returncode} v4={tcp_p['iptables']}")

    # exec so the stub is one process (like real systemctl show); uutils
    # timeout on Ubuntu 26.04 kills only the direct child on -k, so an
    # un-exec'd `sleep` child would outlive the shell and hold stdout open.
    hang_show = (
        "#!/bin/sh\n"
        'if [ "${1:-}" = "is-active" ]; then exit 3; fi\n'
        'trap "" TERM\n'
        "exec sleep 60\n"
    )
    res, tcp_p, _, elapsed = run_stubbed(
        systemctl_body=hang_show, sshd_out="port 2270\n", ss_out=ss_sshd,
    )
    check("stub: hanging systemctl show times out cleanly and applies firewall",
          res.returncode == 0 and elapsed < 10.0
          and "IPv4:loam IPv6:loam" in res.stdout
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2270, 2271},
          f"rc={res.returncode} elapsed={elapsed:.2f}s v4={tcp_p['iptables']}")

    hang_all = "#!/bin/sh\nsleep 60\n"
    res, tcp_p, _, elapsed = run_stubbed(
        systemctl_body=hang_all, sshd_out="port 2270\n", ss_out=ss_sshd,
    )
    check("stub: hanging systemctl (all calls) times out cleanly and applies firewall",
          res.returncode == 0 and elapsed < 12.0
          and "IPv4:loam IPv6:loam" in res.stdout
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2270, 2271},
          f"rc={res.returncode} elapsed={elapsed:.2f}s v4={tcp_p['iptables']}")

    # 8. Ordinary sshd case and firewalld stand-aside unchanged.
    res, tcp_p, udp_p, _ = run_stubbed(
        systemctl_body=systemctl_show_stub(disabled_payload),
        sshd_out="port 2280\n",
        ss_out='LISTEN 0 128 [::]:2281 [::]:* users:(("sshd",pid=600,fd=3))\n',
    )
    check("stub: ordinary sshd case unchanged",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2280, 2281}
          and udp_p["iptables"] == udp_p["ip6tables"] == {443},
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    res, tcp_p, _, _ = run_stubbed(
        systemctl_body=systemctl_show_stub("", firewalld_active=True),
    )
    check("stub: firewalld active still stands aside",
          res.returncode == 0 and "IPv4:firewalld IPv6:firewalld" in res.stdout
          and not tcp_p["iptables"] and not tcp_p["ip6tables"],
          res.stdout.strip())

    # 9. Pre-9.8 and 9.8+ OpenSSH ss filtering: ignore forwarded/session ports
    #    and loopback listeners; keep verified listening daemons (multiple,
    #    manual sshd -p, pre-8.2 raw argv, truncated env -i, shared FD).
    pre98_ss = "\n".join([
        # Listening daemons (should open: 2222, 2223, 2224, 2225, 2226)
        'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=724,fd=3))',
        'LISTEN 0 128 [::]:2223 [::]:* users:(("sshd",pid=726,fd=4))',
        'LISTEN 0 128 *:2224 *:* users:(("sshd",pid=727,fd=3))',
        'LISTEN 0 128 192.0.2.10:2225 0.0.0.0:* users:(("sshd",pid=728,fd=3))',
        'LISTEN 0 128 0.0.0.0:2226 0.0.0.0:* users:(("sshd",pid=724,fd=5),("sshd",pid=738,fd=5))',
        # Pre-9.8 SSH sessions holding remote forwards / X11 (must NEVER open!)
        'LISTEN 0 128 0.0.0.0:6010 0.0.0.0:* users:(("sshd",pid=737,fd=10))',
        'LISTEN 0 128 [::]:6010 [::]:* users:(("sshd",pid=737,fd=11))',
        'LISTEN 0 128 0.0.0.0:9090 0.0.0.0:* users:(("sshd",pid=737,fd=5))',
        'LISTEN 0 128 0.0.0.0:9092 0.0.0.0:* users:(("sshd",pid=738,fd=3))',
        'LISTEN 0 128 [::]:9092 [::]:* users:(("sshd",pid=738,fd=5))',
        'LISTEN 0 128 0.0.0.0:9094 0.0.0.0:* users:(("sshd",pid=739,fd=4))',
        'LISTEN 0 128 0.0.0.0:9095 0.0.0.0:* users:(("sshd",pid=740,fd=4))',
        'LISTEN 0 128 0.0.0.0:9096 0.0.0.0:* users:(("sshd",pid=741,fd=4))',
        'LISTEN 0 128 0.0.0.0:9097 0.0.0.0:* users:(("sshd",pid=742,fd=4))',
        # Unprivileged process spoofing comm="sshd" and listener cmdline (must NEVER open!)
        'LISTEN 0 128 0.0.0.0:9098 0.0.0.0:* users:(("sshd",pid=743,fd=4))',
        # OpenSSH >= 9.8 session holding wide remote forward (must NEVER open!)
        'LISTEN 0 128 0.0.0.0:9099 0.0.0.0:* users:(("sshd-session",pid=750,fd=8))',
        'LISTEN 0 128 [::]:9099 [::]:* users:(("sshd-session",pid=750,fd=10))',
        # Loopback-only listeners (even for verified daemon 724! Must NEVER open!)
        'LISTEN 0 128 127.0.0.1:2291 0.0.0.0:* users:(("sshd",pid=724,fd=8))',
        'LISTEN 0 128 127.0.0.53:2292 0.0.0.0:* users:(("sshd",pid=724,fd=9))',
        'LISTEN 0 128 [::1]:2293 [::]:* users:(("sshd",pid=724,fd=10))',
        'LISTEN 0 128 [::ffff:127.0.0.1]:2294 [::]:* users:(("sshd",pid=724,fd=11))',
        'LISTEN 0 128 ::1:2295 :::* users:(("sshd",pid=724,fd=12))',
        'LISTEN 0 128 192.0.2.1%lo:2296 0.0.0.0:* users:(("sshd",pid=724,fd=13))',
        'LISTEN 0 128 [fe80::1%lo]:2297 [::]:* users:(("sshd",pid=724,fd=14))',
    ]) + "\n"
    pre98_proc = {
        724: (0, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),
        726: (0, 1, b"sshd: /usr/sbin/sshd -p 2223 [listener] 0 of 10-100 startups   \x00", "sshd"),
        727: (0, 1, b"sshd: /usr/sbin\x00D\x00", "sshd"),  # truncated env -i daemon
        728: (0, 1, b"/usr/sbin/sshd\x00-D\x00-o\x00PermitRootLogin=yes\x00-p\x002225\x00", "sshd"),  # raw argv pre-8.2
        729: (0, 724, b"sshd: alice [priv]\x00", "sshd"),
        737: (1000, 729, b"sshd: alice@notty\x00\x00\x00", "sshd"),  # non-root session (-R, -X)
        738: (0, 724, b"sshd: root\x00\x00\x00", "sshd"),  # root session (-R GatewayPorts)
        739: (0, 1, b"sshd: root@pts/0\x00", "sshd"),  # reparented root session (PPid=1)
        740: (0, 724, b"/usr/sbin/sshd\x00-D\x00-R\x00", "sshd"),  # pre-9.8 rexec session child
        741: (0, 1, b"/usr/sbin/sshd\x00-i\x00", "sshd"),  # inetd session
        742: (0, 724, b"/usr/sbin/sshd\x00-D\x00", "sshd"),  # just-forked child of sshd 724
        743: (1000, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),  # non-root spoof
        750: (0, 724, b"sshd-session: root\x00", "sshd-session"),
    }
    res, tcp_p, _, _ = run_stubbed(
        systemctl_body=systemctl_show_stub(disabled_payload),
        sshd_out="port 22\n",
        ss_out=pre98_ss,
        proc_entries=pre98_proc,
    )
    want_daemons = {22, 80, 443, 2222, 2223, 2224, 2225, 2226}
    check("stub: opens only verified off-loopback sshd daemons; ignores pre-9.8/9.8+ forwards & loopback",
          res.returncode == 0
          and tcp_p["iptables"] == tcp_p["ip6tables"] == want_daemons,
          f"v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

    # -- stateful iptables emulator: proves zero-gap in-place refresh, silent
    #    no-op, failed/empty-reading safety, and stand-aside no-ops -----------
    STATEFUL_IPTABLES = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

fam = Path(sys.argv[0]).name
state_path = Path(os.environ["FAKE_IPT_STATE"])
ops_path = Path(os.environ["FAKE_IPT_OPS"])
args = sys.argv[1:]
# Strip -w <secs>
i = 0
clean = []
while i < len(args):
    if args[i] == "-w" and i + 1 < len(args):
        i += 2
        continue
    clean.append(args[i])
    i += 1

data = json.loads(state_path.read_text()) if state_path.exists() else {}
fam_state = data.setdefault(fam, {"policy": "ACCEPT", "chains": {"INPUT": []}})
chains = fam_state["chains"]

def norm_rule(tokens):
    out = []
    j = 0
    while j < len(tokens):
        t = tokens[j]
        if t == "-p" and j + 1 < len(tokens) and tokens[j + 1] in ("tcp", "udp"):
            proto = tokens[j + 1]
            out.extend(["-p", proto])
            if not (j + 3 < len(tokens) and tokens[j + 2] == "-m" and tokens[j + 3] == proto):
                out.extend(["-m", proto])
            j += 2
            continue
        if t == "--ctstate" and j + 1 < len(tokens) and tokens[j + 1] == "ESTABLISHED,RELATED":
            out.extend(["--ctstate", "RELATED,ESTABLISHED"])
            j += 2
            continue
        out.append(t)
        j += 1
    return " ".join(out)

op = clean[0] if clean else ""
mutated = False
rc = 0
if op == "-S":
    ch = clean[1]
    if ch not in chains:
        sys.exit(1)
    if ch == "INPUT":
        print(f"-P INPUT {fam_state['policy']}")
    else:
        print(f"-N {ch}")
    for r in chains[ch]:
        print(f"-A {ch} {r}")
elif op == "-N":
    ch = clean[1]
    if ch in chains:
        sys.exit(1)
    chains[ch] = []
    mutated = True
elif op == "-F":
    ch = clean[1]
    if ch not in chains:
        sys.exit(1)
    chains[ch] = []
    mutated = True
elif op == "-X":
    ch = clean[1]
    if ch not in chains or chains[ch]:
        sys.exit(1)
    del chains[ch]
    mutated = True
elif op == "-E":
    old, new = clean[1], clean[2]
    if old not in chains or new in chains:
        sys.exit(1)
    chains[new] = chains.pop(old)
    chains["INPUT"] = [f"-j {new}" if r == f"-j {old}" else r for r in chains["INPUT"]]
    mutated = True
elif op == "-P":
    fam_state["policy"] = clean[2]
    mutated = True
elif op == "-A":
    ch = clean[1]
    chains[ch].append(norm_rule(clean[2:]))
    mutated = True
elif op == "-I":
    ch = clean[1]
    if len(clean) >= 3 and clean[2].isdigit():
        idx = int(clean[2]) - 1
        rule = norm_rule(clean[3:])
    else:
        idx = 0
        rule = norm_rule(clean[2:])
    chains[ch].insert(idx, rule)
    mutated = True
elif op == "-C":
    ch = clean[1]
    rule = norm_rule(clean[2:])
    rc = 0 if ch in chains and rule in chains[ch] else 1
elif op == "-D":
    ch = clean[1]
    rule = norm_rule(clean[2:])
    if ch in chains and rule in chains[ch]:
        chains[ch].remove(rule)
        mutated = True
    else:
        rc = 1

if mutated:
    state_path.write_text(json.dumps(data))
    # Snapshot chain invariants after every mutation!
    snap = {
        "fam": fam,
        "op": clean,
        "input": list(chains.get("INPUT", [])),
        "chains": {k: list(v) for k, v in chains.items() if k != "INPUT"},
    }
    with ops_path.open("a") as fh:
        fh.write(json.dumps(snap) + "\n")
sys.exit(rc)
'''
    st_tmp = Path(tempfile.mkdtemp(prefix="inbound-fw-stateful-"))
    try:
        st_bin = st_tmp / "bin"
        st_bin.mkdir()
        st_state = st_tmp / "state.json"
        st_ops = st_tmp / "ops.jsonl"
        for fam in ("iptables", "ip6tables"):
            p = st_bin / fam
            p.write_text(STATEFUL_IPTABLES)
            p.chmod(0o755)
        (st_bin / "ufw").write_text("#!/bin/sh\necho 'Status: inactive'\n")
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 2222'\n")
        (st_bin / "ss").write_text("#!/bin/sh\nexit 0\n")
        (st_bin / "systemctl").write_text(systemctl_show_stub(
            show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                       listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
        ))
        for f in st_bin.iterdir():
            f.chmod(0o755)
        st_sh = st_tmp / "firewall.sh"
        st_sh.write_text(script)
        st_sh.chmod(0o755)

        st_proc = st_tmp / "proc"
        st_proc.mkdir()
        def run_st(*args: str, script_path: Path = st_sh) -> tuple[subprocess.CompletedProcess, list[dict]]:
            st_ops.unlink(missing_ok=True)
            env = {
                "PATH": f"{st_bin}:/usr/sbin:/usr/bin:/sbin:/bin",
                "FAKE_IPT_STATE": str(st_state),
                "FAKE_IPT_OPS": str(st_ops),
                "LOAM_INBOUND_LOCK": str(st_tmp / "fw.lock"),
                "LOAM_PROC_DIR": str(st_proc),
            }
            proc = subprocess.run([str(script_path), *args], env=env, capture_output=True, text=True, timeout=15)
            ops = [json.loads(line) for line in st_ops.read_text().splitlines()] if st_ops.exists() else []
            return proc, ops

        def st_tcp_ports(fam: str) -> list[int]:
            d = json.loads(st_state.read_text())
            out = []
            for r in d[fam]["chains"].get(dep.INBOUND_CHAIN, []):
                if r.startswith("-p tcp ") and r.endswith(" -j ACCEPT") and "--dport " in r:
                    out.append(int(r.split("--dport ")[1].split()[0]))
            return out

        # 1. Cold start builds chain before linking in INPUT.
        r1, ops1 = run_st()
        check("stateful: cold apply raises IPv4 and IPv6 with 2222",
              r1.returncode == 0 and r1.stdout.strip() == "inbound: IPv4:loam IPv6:loam"
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443, 2222},
              f"rc={r1.returncode} out={r1.stdout!r}")
        # Verify at the moment INPUT first received -j LOAM-INBOUND, LOAM-INBOUND already ended with -j DROP.
        link_ops = [o for o in ops1 if o["op"][:2] == ["-A", "INPUT"]]
        check("stateful: cold apply populates chain including DROP before linking INPUT",
              len(link_ops) == 2 and all(o["chains"][dep.INBOUND_CHAIN][-1] == "-j DROP" for o in link_ops))

        # 2. Steady-state refresh: 0 mutations, completely silent.
        r2, ops2 = run_st("refresh")
        check("stateful: steady-state refresh makes 0 iptables mutations and stays silent",
              r2.returncode == 0 and r2.stdout == "" and r2.stderr == "" and ops2 == [],
              f"out={r2.stdout!r} ops={len(ops2)}")

        # 3. Repeated full apply when unchanged: 0 mutations!
        r3, ops3 = run_st()
        check("stateful: repeated full apply when unchanged makes 0 iptables mutations",
              r3.returncode == 0 and r3.stdout.strip() == "inbound: IPv4:loam IPv6:loam" and ops3 == [],
              f"ops={len(ops3)}")

        # 4. Port changes 2222 -> 2223: zero gap at every single iptables mutation!
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 2223'\n")
        (st_bin / "sshd").chmod(0o755)
        r4, ops4 = run_st("refresh")
        gap_free = True
        add_before_del = True
        for fam in ("iptables", "ip6tables"):
            fops = [o for o in ops4 if o["fam"] == fam]
            if not fops:
                gap_free = False
            saw_add = False
            saw_del_before_add = False
            for o in fops:
                if o["op"][0] == "-F":
                    gap_free = False
                if f"-j {dep.INBOUND_CHAIN}" not in o["input"]:
                    gap_free = False
                ch = o["chains"].get(dep.INBOUND_CHAIN, [])
                if not ch or ch[-1] != "-j DROP":
                    gap_free = False
                if "-p tcp -m tcp --dport 22 -j ACCEPT" not in ch:
                    gap_free = False
                if o["op"][0] == "-I" and "2223" in o["op"]:
                    saw_add = True
                if o["op"][0] == "-D" and "2222" in o["op"] and not saw_add:
                    saw_del_before_add = True
            if not saw_add or saw_del_before_add:
                add_before_del = False
        check("stateful: 2222->2223 refresh is gap-free, never flushes, adds 2223 before removing 2222",
              r4.returncode == 0 and gap_free and add_before_del
              and "+tcp:2223" in r4.stdout and "-tcp:2222" in r4.stdout
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443, 2223},
              f"out={r4.stdout!r} v4={st_tcp_ports('iptables')} gap_free={gap_free} order={add_before_del}")

        # 5. Next refresh is silent and 0 mutations again.
        r5, ops5 = run_st("refresh")
        check("stateful: post-change refresh is quiet with 0 mutations",
              r5.returncode == 0 and r5.stdout == "" and ops5 == [])

        # 6. Failed or empty readings NEVER remove port 2223.
        # 6a. sshd -T fails (config typo)
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'bad config' >&2\nexit 255\n")
        (st_bin / "sshd").chmod(0o755)
        rf1, ops_f1 = run_st("refresh")
        check("stateful: failed sshd -T never removes currently allowed port 2223",
              rf1.returncode == 0 and rf1.stdout == "" and ops_f1 == []
              and 2223 in st_tcp_ports("iptables") and 2223 in st_tcp_ports("ip6tables"))

        # 6b. sshd -T returns empty stdout
        (st_bin / "sshd").write_text("#!/bin/sh\nexit 0\n")
        (st_bin / "sshd").chmod(0o755)
        rf2, ops_f2 = run_st("refresh")
        check("stateful: empty sshd -T never removes currently allowed port 2223",
              rf2.returncode == 0 and rf2.stdout == "" and ops_f2 == []
              and 2223 in st_tcp_ports("iptables"))

        # 6c. Partial failure: sshd -T fails while ssh.socket adds 2224 -> 2224 added, 2223 kept!
        (st_bin / "systemctl").write_text(systemctl_show_stub(
            show_block("ssh.socket", active="active", unit_file="enabled",
                       listens=("[::]:2224 (Stream)",)) + "\n" + not_found_sshd
        ))
        (st_bin / "systemctl").chmod(0o755)
        rf3, ops_f3 = run_st("refresh")
        check("stateful: partial failure still adds new port 2224 and keeps existing 2223",
              rf3.returncode == 0 and "+tcp:2224" in rf3.stdout and "-tcp:2223" not in rf3.stdout
              and {22, 80, 443, 2223, 2224} == set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")),
              f"out={rf3.stdout!r} v4={st_tcp_ports('iptables')}")

        # 6d. ss fails -> neither 2223 nor 2224 removed
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 22'\n")
        (st_bin / "sshd").chmod(0o755)
        (st_bin / "ss").write_text("#!/bin/sh\nexit 1\n")
        (st_bin / "ss").chmod(0o755)
        (st_bin / "systemctl").write_text(systemctl_show_stub(
            show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                       listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
        ))
        (st_bin / "systemctl").chmod(0o755)
        rf4, ops_f4 = run_st("refresh")
        check("stateful: failed ss never removes currently allowed ports",
              rf4.returncode == 0 and ops_f4 == []
              and {2223, 2224}.issubset(set(st_tcp_ports("iptables"))))

        # 6e. systemctl show fails or returns empty -> ports not removed
        (st_bin / "ss").write_text("#!/bin/sh\nexit 0\n")
        (st_bin / "ss").chmod(0o755)
        (st_bin / "systemctl").write_text(systemctl_show_stub("", rc=1))
        (st_bin / "systemctl").chmod(0o755)
        rf5, ops_f5 = run_st("refresh")
        (st_bin / "systemctl").write_text(systemctl_show_stub("", rc=0))
        (st_bin / "systemctl").chmod(0o755)
        rf6, ops_f6 = run_st("refresh")
        check("stateful: failed or empty systemctl show never removes currently allowed ports",
              rf5.returncode == 0 and ops_f5 == [] and rf6.returncode == 0 and ops_f6 == []
              and {2223, 2224}.issubset(set(st_tcp_ports("iptables"))))

        # 6f. Once all three readings recover cleanly (back to port 22), old ports close while 22 stays!
        (st_bin / "systemctl").write_text(systemctl_show_stub(
            show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                       listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
        ))
        (st_bin / "systemctl").chmod(0o755)
        rf7, ops_f7 = run_st("refresh")
        check("stateful: once readings succeed, obsolete ports close and 22 stays open",
              rf7.returncode == 0 and "-tcp:2223" in rf7.stdout and "-tcp:2224" in rf7.stdout
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443},
              f"out={rf7.stdout!r} v4={st_tcp_ports('iptables')}")

        # 6g. Config edited (2222->2223) before sshd restarted while pre-9.8 root session holds 9092:
        #     both 2222 (live daemon) and 2223 (sshd -T) open, 9092 NEVER opens; once sshd restarts
        #     onto 2223, 2222 closes even with the root session still active!
        write_fake_proc(st_proc, {
            724: (0, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),
            738: (0, 724, b"sshd: root\x00\x00\x00", "sshd"),
        })
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 2223'\n")
        (st_bin / "sshd").chmod(0o755)
        (st_bin / "ss").write_text(
            "#!/bin/sh\n"
            'echo \'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=724,fd=3))\'\n'
            'echo \'LISTEN 0 128 0.0.0.0:9092 0.0.0.0:* users:(("sshd",pid=738,fd=3))\'\n'
        )
        (st_bin / "ss").chmod(0o755)
        rf8, _ = run_st("refresh")
        check("stateful: pre-restart edit keeps daemon 2222 + new 2223 open and ignores root forward 9092",
              rf8.returncode == 0
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443, 2222, 2223},
              f"out={rf8.stdout!r} v4={st_tcp_ports('iptables')}")
        # Now daemon restarts onto 2223 while reparented root session still holds 9092 -> 2222 closes!
        write_fake_proc(st_proc, {
            725: (0, 1, b"sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups\x00", "sshd"),
            738: (0, 1, b"sshd: root\x00\x00\x00", "sshd"),
        })
        (st_bin / "ss").write_text(
            "#!/bin/sh\n"
            'echo \'LISTEN 0 128 0.0.0.0:2223 0.0.0.0:* users:(("sshd",pid=725,fd=3))\'\n'
            'echo \'LISTEN 0 128 0.0.0.0:9092 0.0.0.0:* users:(("sshd",pid=738,fd=3))\'\n'
        )
        (st_bin / "ss").chmod(0o755)
        rf9, _ = run_st("refresh")
        check("stateful: after restart onto 2223, old 2222 closes even while root session holds 9092",
              rf9.returncode == 0 and "-tcp:2222" in rf9.stdout
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443, 2223},
              f"out={rf9.stdout!r} v4={st_tcp_ports('iptables')}")

        # 6h. Indeterminate ss pid (missing /proc, unrecognized root cmdline, or missing pid=):
        #     NEVER adds the unverified port, NEVER removes existing 2223, and still lets sshd -T add 2225!
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 2225'\n")
        (st_bin / "sshd").chmod(0o755)
        # Missing /proc/888:
        (st_bin / "ss").write_text(
            "#!/bin/sh\n"
            'echo \'LISTEN 0 128 0.0.0.0:9998 0.0.0.0:* users:(("sshd",pid=888,fd=3))\'\n'
        )
        (st_bin / "ss").chmod(0o755)
        rf10, _ = run_st("refresh")
        check("stateful: unreadable /proc adds nothing (9998 blocked), keeps 2223, still adds sshd -T 2225",
              rf10.returncode == 0
              and set(st_tcp_ports("iptables")) == set(st_tcp_ports("ip6tables")) == {22, 80, 443, 2223, 2225},
              f"out={rf10.stdout!r} v4={st_tcp_ports('iptables')}")
        # Unrecognized root cmdline & missing pid= in ss:
        write_fake_proc(st_proc, {889: (0, 1, b"mystery-wrapper\x00--serve\x00", "sshd")})
        (st_bin / "sshd").write_text("#!/bin/sh\necho 'port 22'\n")
        (st_bin / "sshd").chmod(0o755)
        (st_bin / "ss").write_text(
            "#!/bin/sh\n"
            'echo \'LISTEN 0 128 0.0.0.0:9997 0.0.0.0:* users:(("sshd",pid=889,fd=3))\'\n'
            'echo \'LISTEN 0 128 0.0.0.0:9996 0.0.0.0:* users:(("sshd",fd=4))\'\n'
        )
        (st_bin / "ss").chmod(0o755)
        rf11, ops_f11 = run_st("refresh")
        check("stateful: unknown root cmdline or missing pid= adds nothing and removes nothing",
              rf11.returncode == 0 and rf11.stdout == "" and ops_f11 == []
              and set(st_tcp_ports("iptables")) == {22, 80, 443, 2223, 2225},
              f"out={rf11.stdout!r} v4={st_tcp_ports('iptables')}")
        # Clean ss restores pruning:
        (st_bin / "ss").write_text("#!/bin/sh\nexit 0\n")
        (st_bin / "ss").chmod(0o755)
        rf12, _ = run_st("refresh")
        check("stateful: clean ss after indeterminate allows closing obsolete 2223/2225",
              rf12.returncode == 0 and set(st_tcp_ports("iptables")) == {22, 80, 443},
              f"out={rf12.stdout!r} v4={st_tcp_ports('iptables')}")

        # 7. MANAGE=no, ufw, firewalld, own-rules: refresh does nothing and stays silent!
        off_sh = st_tmp / "off.sh"
        off_sh.write_text(script.replace("MANAGE=yes", "MANAGE=no"))
        off_sh.chmod(0o755)
        rm_off, ops_off = run_st("refresh", script_path=off_sh)
        check("stateful: MANAGE=no refresh is a silent no-op",
              rm_off.returncode == 0 and rm_off.stdout == "" and ops_off == [])

        # Clear chain to simulate a ufw / firewalld / own-rules host where Loam stood aside.
        st_state.unlink(missing_ok=True)
        (st_bin / "ufw").write_text("#!/bin/sh\necho 'Status: active'\n")
        (st_bin / "ufw").chmod(0o755)
        r_ufw, ops_ufw = run_st("refresh")
        (st_bin / "ufw").write_text("#!/bin/sh\necho 'Status: inactive'\n")
        (st_bin / "ufw").chmod(0o755)
        (st_bin / "systemctl").write_text(systemctl_show_stub("", firewalld_active=True))
        (st_bin / "systemctl").chmod(0o755)
        r_fwd, ops_fwd = run_st("refresh")
        st_state.write_text(json.dumps({
            "iptables": {"policy": "DROP", "chains": {"INPUT": []}},
            "ip6tables": {"policy": "DROP", "chains": {"INPUT": []}},
        }))
        (st_bin / "systemctl").write_text(systemctl_show_stub(not_found_sshd))
        (st_bin / "systemctl").chmod(0o755)
        r_own, ops_own = run_st("refresh")
        check("stateful: ufw, firewalld, and own-rules refresh are silent no-ops",
              r_ufw.returncode == 0 and r_ufw.stdout == "" and ops_ufw == []
              and r_fwd.returncode == 0 and r_fwd.stdout == "" and ops_fwd == []
              and r_own.returncode == 0 and r_own.stdout == "" and ops_own == [])
    finally:
        shutil.rmtree(st_tmp, ignore_errors=True)

    # -- real systemd (private user manager) + generated shell ---------------
    if PrivateManager is None:
        print("SKIP  real systemd: private_systemd unavailable")
    else:
        pm_root = Path(tempfile.mkdtemp(prefix="inbound-fw-sd-"))
        pm = PrivateManager(pm_root)
        cfg_dir = pm_root / "config" / "systemd" / "user"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        orig_env = pm.env
        pm.env = lambda: {**orig_env(), "SYSTEMD_UNIT_PATH": f"{cfg_dir}:{pm.unit_dir}:/usr/lib/systemd/user"}
        try:
            pm.start()
            (cfg_dir / "ssh.service").write_text(
                "[Unit]\nDescription=Test SSH\n[Service]\nExecStart=/bin/sleep 60\n"
            )
            (cfg_dir / "ssh.socket").write_text(
                "[Unit]\nDescription=Test SSH Socket\n[Socket]\nListenStream=22\nAccept=no\n"
                "[Install]\nWantedBy=sockets.target\n"
            )
            dropin = cfg_dir / "ssh.socket.d"
            dropin.mkdir()
            (dropin / "override.conf").write_text(
                "[Socket]\n"
                "ListenStream=\n"
                "ListenStream=2222\n"
                "ListenStream=0.0.0.0:2223\n"
                "ListenStream=127.0.0.1:2291\n"
                "ListenStream=[::1]:2292\n"
                f"ListenStream={pm_root / 'ssh.sock'}\n"
                "ListenDatagram=2293\n"
            )
            pm.systemctl("enable", "ssh.socket")
            pm.systemctl("daemon-reload")
            env_exports = "\n".join(
                f"export {k}='{v}'" for k, v in pm.env().items()
            )
            sd_shim = (
                "#!/bin/sh\n"
                'if [ "${1:-}" = "is-active" ]; then exit 3; fi\n'
                f"{env_exports}\n"
                "unset DBUS_SESSION_BUS_ADDRESS\n"
                'exec /usr/bin/systemctl --user "$@"\n'
            )
            res, tcp_p, _, _ = run_stubbed(systemctl_body=sd_shim, sshd_out="port 22\n")
            check("real systemd: enabled & inactive drop-in opens 2222/2223, ignores loopback/unix/udp",
                  res.returncode == 0
                  and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443, 2222, 2223},
                  f"rc={res.returncode} v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

            pm.systemctl("disable", "ssh.socket")
            pm.systemctl("daemon-reload")
            res, tcp_p, _, _ = run_stubbed(systemctl_body=sd_shim, sshd_out="port 22\n")
            check("real systemd: disabled & inactive drop-in opens nothing extra",
                  res.returncode == 0
                  and tcp_p["iptables"] == tcp_p["ip6tables"] == {22, 80, 443},
                  f"rc={res.returncode} v4={tcp_p['iptables']} v6={tcp_p['ip6tables']}")

            # End-to-end real systemd timer: enable ssh.socket on 2222, start rendered
            # refresh unit+timer (overridden to 1s cadence), change override.conf to 2225
            # + daemon-reload, and verify the timer refreshes the stateful chain automatically.
            sd_tmp = Path(tempfile.mkdtemp(prefix="inbound-fw-timer-"))
            try:
                t_bin = sd_tmp / "bin"
                t_bin.mkdir()
                t_state = sd_tmp / "state.json"
                t_ops = sd_tmp / "ops.jsonl"
                for fam in ("iptables", "ip6tables"):
                    p = t_bin / fam
                    p.write_text(STATEFUL_IPTABLES)
                    p.chmod(0o755)
                (t_bin / "ufw").write_text("#!/bin/sh\necho 'Status: inactive'\n")
                (t_bin / "sshd").write_text("#!/bin/sh\necho 'port 22'\n")
                (t_bin / "ss").write_text("#!/bin/sh\nexit 0\n")
                (t_bin / "systemctl").write_text(sd_shim)
                for f in t_bin.iterdir():
                    f.chmod(0o755)
                t_sh = sd_tmp / "firewall.sh"
                t_sh.write_text(script)
                t_sh.chmod(0o755)

                (dropin / "override.conf").write_text("[Socket]\nListenStream=\nListenStream=2222\n")
                pm.systemctl("enable", "ssh.socket")
                pm.systemctl("daemon-reload")
                t_env = {
                    "PATH": f"{t_bin}:/usr/sbin:/usr/bin:/sbin:/bin",
                    "FAKE_IPT_STATE": str(t_state),
                    "FAKE_IPT_OPS": str(t_ops),
                    "LOAM_INBOUND_LOCK": str(sd_tmp / "fw.lock"),
                }
                init_r = subprocess.run([str(t_sh)], env=t_env, capture_output=True, text=True, timeout=15)
                init_ok = init_r.returncode == 0 and t_state.exists()

                # Install the rendered refresh unit + timer into the private manager,
                # rewriting only the script path + env and shortening the timer to 1s.
                svc_text = (
                    dep.inbound_firewall_refresh_unit()
                    .replace(str(dep.INBOUND_FIREWALL_SCRIPT), str(t_sh))
                    .replace(
                        "[Service]\n",
                        "[Service]\n"
                        f"Environment=PATH={t_env['PATH']}\n"
                        f"Environment=FAKE_IPT_STATE={t_state}\n"
                        f"Environment=FAKE_IPT_OPS={t_ops}\n"
                        f"Environment=LOAM_INBOUND_LOCK={t_env['LOAM_INBOUND_LOCK']}\n",
                    )
                )
                tmr_text = (
                    dep.inbound_firewall_refresh_timer()
                    .replace("OnActiveSec=1min", "OnActiveSec=1s")
                    .replace("OnUnitInactiveSec=1min", "OnUnitInactiveSec=1s")
                    .replace("AccuracySec=5s", "AccuracySec=100ms")
                )
                (cfg_dir / dep.INBOUND_REFRESH_SERVICE).write_text(svc_text)
                (cfg_dir / dep.INBOUND_REFRESH_TIMER_NAME).write_text(tmr_text)
                pm.systemctl("daemon-reload")
                pm.systemctl("enable", "--now", dep.INBOUND_REFRESH_TIMER_NAME)

                # Change ssh.socket override from 2222 -> 2225 and reload systemd.
                (dropin / "override.conf").write_text("[Socket]\nListenStream=\nListenStream=2225\n")
                pm.systemctl("daemon-reload")

                deadline = time.monotonic() + 8.0
                got_ports: set[int] = set()
                while time.monotonic() < deadline:
                    if t_state.exists():
                        d = json.loads(t_state.read_text())
                        got_ports = {
                            int(r.split("--dport ")[1].split()[0])
                            for r in d.get("iptables", {}).get("chains", {}).get(dep.INBOUND_CHAIN, [])
                            if r.startswith("-p tcp ") and "--dport " in r
                        }
                        if got_ports == {22, 80, 443, 2225}:
                            break
                    time.sleep(0.2)
                pm.systemctl("disable", "--now", dep.INBOUND_REFRESH_TIMER_NAME)
                check("real systemd timer: ssh.socket override 2222->2225 auto-refreshes firewall",
                      init_ok and got_ports == {22, 80, 443, 2225},
                      f"init_ok={init_ok} ports={got_ports}")
            finally:
                shutil.rmtree(sd_tmp, ignore_errors=True)
        except PrivateManagerUnavailable as exc:
            print(f"SKIP  real systemd: {exc}")
        finally:
            pm.stop()
            shutil.rmtree(pm_root, ignore_errors=True)

    # -- for real, in a network namespace of its own -------------------------
    can = (shutil.which("unshare") and shutil.which("iptables") or Path("/usr/sbin/iptables").exists()) \
        and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
    if not can:
        print("SKIP  live run: needs sudo -n, unshare and iptables")
    else:
        tmp = Path(tempfile.mkdtemp(prefix="inbound-fw-"))
        try:
            fake = tmp / "bin"
            fake.mkdir()
            # No ufw, no firewalld, an sshd on 2222: the namespace's own world.
            (fake / "ufw").write_text("#!/bin/sh\necho 'Status: inactive'\n")
            (fake / "systemctl").write_text("#!/bin/sh\nexit 3\n")
            (fake / "sshd").write_text("#!/bin/sh\necho 'port 2222'\n")
            (fake / "ss").write_text("#!/bin/sh\nexit 0\n")
            for f in fake.iterdir():
                f.chmod(0o755)
            sh = tmp / "firewall.sh"
            sh.write_text(script)
            sh.chmod(0o755)
            path = f"{fake}:/usr/sbin:/usr/bin:/sbin:/bin"

            def ns(body: str, timeout_s: float = 20.0) -> subprocess.CompletedProcess:
                try:
                    return subprocess.run(
                        ["sudo", "-n", "unshare", "-n", "env", f"PATH={path}",
                         "sh", "-c", body],
                        capture_output=True, text=True, timeout=timeout_s,
                    )
                except subprocess.TimeoutExpired as exc:
                    return subprocess.CompletedProcess(
                        ["sh", "-c", body], -1, exc.stdout or "", f"timed out after {timeout_s}s"
                    )

            res = ns(f"{sh} && {sh} && iptables -S INPUT && iptables -S {dep.INBOUND_CHAIN} "
                     f"&& ip6tables -S INPUT && ip6tables -S {dep.INBOUND_CHAIN} && {sh} status")
            out = res.stdout
            check("live: applies twice cleanly", res.returncode == 0, res.stderr.strip()[-120:])
            check("live: one jump, IPv4 and IPv6",
                  out.count(f"-A INPUT -j {dep.INBOUND_CHAIN}") == 2, out[-200:])
            check("live: SSH on sshd's port and 22, 80, 443 TCP, 443 UDP open",
                  all(f"-p tcp -m tcp --dport {p} -j ACCEPT" in out for p in (22, 2222, 80, 443))
                  and "-p udp -m udp --dport 443 -j ACCEPT" in out)
            check("live: status says Loam guards both", out.strip().endswith("inbound: IPv4:loam IPv6:loam"),
                  out.strip().splitlines()[-1])

            # Socket-only port (enabled & inactive at boot; sshd_config still on 22).
            (fake / "sshd").write_text("#!/bin/sh\necho 'port 22'\n")
            (fake / "systemctl").write_text(systemctl_show_stub(
                show_block(
                    "ssh.socket", active="inactive", unit_file="enabled",
                    listens=("[::]:2222 (Stream)", "0.0.0.0:2223 (Stream)",
                             "127.0.0.1:2291 (Stream)", "/run/ssh.sock (Stream)"),
                ) + "\n" + not_found_sshd
            ))
            (fake / "systemctl").chmod(0o755)
            res = ns(f"{sh} && echo '===V4===' && iptables -S {dep.INBOUND_CHAIN} "
                     f"&& echo '===V6===' && ip6tables -S {dep.INBOUND_CHAIN}")
            v4_out = res.stdout.split("===V4===")[1].split("===V6===")[0] if "===V6===" in res.stdout else ""
            v6_out = res.stdout.split("===V6===")[1] if "===V6===" in res.stdout else ""
            check("live: socket-only ports open on both IPv4 and IPv6 (loopback ignored)",
                  res.returncode == 0
                  and all(f"-p tcp -m tcp --dport {p} -j ACCEPT" in v4_out for p in (22, 2222, 2223, 80, 443))
                  and all(f"-p tcp -m tcp --dport {p} -j ACCEPT" in v6_out for p in (22, 2222, 2223, 80, 443))
                  and "--dport 2291" not in v4_out and "--dport 2291" not in v6_out,
                  res.stdout[-300:])

            # Disabled & inactive socket opens nothing extra in kernel tables.
            (fake / "systemctl").write_text(systemctl_show_stub(
                show_block(
                    "ssh.socket", active="inactive", unit_file="disabled", wanted="",
                    listens=("[::]:2222 (Stream)",),
                ) + "\n" + not_found_sshd
            ))
            (fake / "systemctl").chmod(0o755)
            res = ns(f"{sh} && iptables -S {dep.INBOUND_CHAIN} && ip6tables -S {dep.INBOUND_CHAIN}")
            check("live: disabled & inactive ssh.socket opens nothing extra",
                  res.returncode == 0 and "--dport 2222" not in res.stdout, res.stdout[-240:])

            # Hanging systemctl still raises the wall in kernel tables.
            (fake / "sshd").write_text("#!/bin/sh\necho 'port 2224'\n")
            (fake / "systemctl").write_text("#!/bin/sh\nsleep 60\n")
            (fake / "systemctl").chmod(0o755)
            t0 = time.monotonic()
            res = ns(f"{sh} && iptables -S {dep.INBOUND_CHAIN} && ip6tables -S {dep.INBOUND_CHAIN}")
            elapsed = time.monotonic() - t0
            check("live: hanging systemctl still raises IPv4 and IPv6 chains promptly",
                  res.returncode == 0 and elapsed < 12.0
                  and res.stdout.count("-p tcp -m tcp --dport 2224 -j ACCEPT") == 2,
                  f"rc={res.returncode} elapsed={elapsed:.2f}s")

            # Restore ordinary sshd + inactive systemctl for remaining stand-aside checks.
            (fake / "sshd").write_text("#!/bin/sh\necho 'port 2222'\n")
            (fake / "systemctl").write_text("#!/bin/sh\nexit 3\n")
            (fake / "systemctl").chmod(0o755)

            res = ns(f"{sh} >/dev/null && iptables -P INPUT DROP && {sh} && iptables -S INPUT")
            check("live: an INPUT DROP policy of the server's own: stands aside, chain gone",
                  "IPv4:own-rules" in res.stdout and "IPv6:loam" in res.stdout
                  and f"-j {dep.INBOUND_CHAIN}" not in res.stdout, res.stdout[-200:])
            (fake / "ufw").write_text("#!/bin/sh\necho 'Status: active'\n")
            res = ns(f"{sh}")
            check("live: ufw active: stands aside for both", "IPv4:ufw IPv6:ufw" in res.stdout,
                  res.stdout.strip())
            (fake / "ufw").write_text("#!/bin/sh\necho 'Status: inactive'\n")
            off = tmp / "off.sh"
            off.write_text(script.replace("MANAGE=yes", "MANAGE=no"))
            off.chmod(0o755)
            res = ns(f"{sh} >/dev/null && {off} && iptables -S INPUT")
            check("live: manage = false takes it out", "IPv4:off" in res.stdout
                  and f"-j {dep.INBOUND_CHAIN}" not in res.stdout, res.stdout[-160:])

            # Real sshd -T reading a real sshd_config + sshd_config.d drop-in,
            # plus live kernel in-place refresh and failed-reading guard.
            real_sshd = shutil.which("sshd") or ("/usr/sbin/sshd" if Path("/usr/sbin/sshd").exists() else None)
            if real_sshd:
                cfg_dir_s = tmp / "sshcfg"
                drop_dir_s = cfg_dir_s / "sshd_config.d"
                drop_dir_s.mkdir(parents=True)
                main_cfg = cfg_dir_s / "sshd_config"
                main_cfg.write_text(f"Include {drop_dir_s}/*.conf\nPort 2222\n")
                (fake / "sshd").write_text(f"#!/bin/sh\nexec {shlex.quote(real_sshd)} -f {shlex.quote(str(main_cfg))} \"$@\"\n")
                (fake / "sshd").chmod(0o755)
                (fake / "systemctl").write_text(systemctl_show_stub(
                    show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                               listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
                ))
                (fake / "systemctl").chmod(0o755)
                # 1. Apply on 2222, steady refresh quiet, then add drop-in Port 2229,
                #    remove Port 2222 from main_cfg -> refresh opens 2229 & closes 2222;
                #    corrupt config -> sshd -T fails -> 2229 stays open!
                res = ns(
                    f"{sh} >/dev/null"
                    f" && OUT0=$({sh} refresh)"
                    f" && echo \"STEADY=[$OUT0]\""
                    f" && printf 'Include {drop_dir_s}/*.conf\\n' > {main_cfg}"
                    f" && printf 'Port 2229\\n' > {drop_dir_s}/99-custom.conf"
                    f" && OUT1=$({sh} refresh)"
                    f" && echo \"CHANGE=[$OUT1]\""
                    f" && echo '===AFTER_CHANGE==='"
                    f" && iptables -S {dep.INBOUND_CHAIN} && ip6tables -S {dep.INBOUND_CHAIN}"
                    f" && printf 'NotAValidDirective yes\\n' > {drop_dir_s}/99-custom.conf"
                    f" && OUT2=$({sh} refresh)"
                    f" && echo \"BADCFG=[$OUT2]\""
                    f" && echo '===AFTER_BADCFG==='"
                    f" && iptables -S {dep.INBOUND_CHAIN}"
                )
                after_chg = res.stdout.split("===AFTER_CHANGE===")[1].split("===AFTER_BADCFG===")[0] if "===AFTER_BADCFG===" in res.stdout else ""
                after_bad = res.stdout.split("===AFTER_BADCFG===")[1] if "===AFTER_BADCFG===" in res.stdout else ""
                check("live real sshd -T: drop-in 2222->2229 refreshes in-place, steady quiet, bad config preserves 2229",
                      res.returncode == 0
                      and "STEADY=[]" in res.stdout
                      and "+tcp:2229" in res.stdout and "-tcp:2222" in res.stdout
                      and after_chg.count("--dport 2229 -j ACCEPT") == 2
                      and "--dport 2222" not in after_chg
                      and after_chg.count("--dport 22 -j ACCEPT") == 2
                      and "BADCFG=[]" in res.stdout
                      and "--dport 2229 -j ACCEPT" in after_bad,
                      res.stdout[-400:])

            # Real packet-level proof in two disposable network namespaces joined by a veth pair:
            # new SSH port gets through after refresh, established session on old port survives,
            # old port closes to new connections, 22 stays open, unrelated port stays blocked.
            has_ip = shutil.which("ip") or ("/usr/sbin/ip" if Path("/usr/sbin/ip").exists() else None)
            if has_ip:
                (fake / "sshd").write_text("#!/bin/sh\ncat \"$FAKE_SSHD_PORT\"\n")
                (fake / "sshd").chmod(0o755)
                (fake / "systemctl").write_text(systemctl_show_stub(
                    show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                               listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
                ))
                (fake / "systemctl").chmod(0o755)
                port_file = tmp / "sshd_port.txt"
                port_file.write_text("port 2222\n")
                veth_probe = tmp / "veth_probe.py"
                veth_probe.write_text(
                    "import os, socket, subprocess, sys, threading, time\n"
                    "sh, port_file = sys.argv[1], sys.argv[2]\n"
                    "def run(cmd): subprocess.run(cmd, check=True)\n"
                    "def serve(sock):\n"
                    "    while True:\n"
                    "        try:\n"
                    "            conn, _ = sock.accept()\n"
                    "        except OSError:\n"
                    "            break\n"
                    "        def handle(c):\n"
                    "            try:\n"
                    "                while True:\n"
                    "                    b = c.recv(64)\n"
                    "                    if not b: break\n"
                    "                    c.sendall(b)\n"
                    "            except OSError:\n"
                    "                pass\n"
                    "            finally:\n"
                    "                c.close()\n"
                    "        threading.Thread(target=handle, args=(conn,), daemon=True).start()\n"
                    "listeners = []\n"
                    "for p in (22, 2222, 2223, 9999):\n"
                    "    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)\n"
                    "    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                    "    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)\n"
                    "    s.bind(('::', p))\n"
                    "    s.listen(16)\n"
                    "    listeners.append(s)\n"
                    "    threading.Thread(target=serve, args=(s,), daemon=True).start()\n"
                    "run([sh])\n"
                    "# Spawn client in a separate netns connected via veth pair\n"
                    "client_py = '''\n"
                    "import os, socket, sys, time\n"
                    "ctrl = sys.argv[1]\n"
                    "def can_connect(addr, port, fam):\n"
                    "    s = socket.socket(fam, socket.SOCK_STREAM)\n"
                    "    s.settimeout(0.6)\n"
                    "    try:\n"
                    "        s.connect((addr, port))\n"
                    "        s.sendall(b'hi')\n"
                    "        ok = s.recv(8) == b'hi'\n"
                    "        s.close()\n"
                    "        return ok\n"
                    "    except OSError:\n"
                    "        s.close()\n"
                    "        return False\n"
                    "# Wait for veth IPv4/IPv6 to be configured\n"
                    "for _ in range(50):\n"
                    "    if can_connect('10.200.99.2', 2222, socket.AF_INET) and can_connect('fd00:200:99::2', 2222, socket.AF_INET6):\n"
                    "        break\n"
                    "    time.sleep(0.1)\n"
                    "# Hold an established connection on 2222 across the port switch\n"
                    "est = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                    "est.settimeout(2.0)\n"
                    "est.connect(('10.200.99.2', 2222))\n"
                    "est.sendall(b'before')\n"
                    "assert est.recv(16) == b'before'\n"
                    "b_2222_v4 = can_connect('10.200.99.2', 2222, socket.AF_INET)\n"
                    "b_2223_v4 = can_connect('10.200.99.2', 2223, socket.AF_INET)\n"
                    "b_2223_v6 = can_connect('fd00:200:99::2', 2223, socket.AF_INET6)\n"
                    "b_9999_v4 = can_connect('10.200.99.2', 9999, socket.AF_INET)\n"
                    "open(ctrl + '.ready', 'w').write('1')\n"
                    "while not os.path.exists(ctrl + '.switched'):\n"
                    "    time.sleep(0.05)\n"
                    "# Verify established session on 2222 STILL works\n"
                    "est.sendall(b'after')\n"
                    "est_ok = est.recv(16) == b'after'\n"
                    "est.close()\n"
                    "a_2223_v4 = can_connect('10.200.99.2', 2223, socket.AF_INET)\n"
                    "a_2223_v6 = can_connect('fd00:200:99::2', 2223, socket.AF_INET6)\n"
                    "a_2222_v4 = can_connect('10.200.99.2', 2222, socket.AF_INET)\n"
                    "a_22_v4 = can_connect('10.200.99.2', 22, socket.AF_INET)\n"
                    "a_9999_v4 = can_connect('10.200.99.2', 9999, socket.AF_INET)\n"
                    "print(f'RESULT before=({b_2222_v4},{b_2223_v4},{b_2223_v6},{b_9999_v4}) after=({est_ok},{a_2223_v4},{a_2223_v6},{a_2222_v4},{a_22_v4},{a_9999_v4})')\n"
                    "'''\n"
                    "ctrl = port_file + '.ctrl'\n"
                    "cproc = subprocess.Popen(['unshare', '-n', sys.executable, '-c', client_py, ctrl], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n"
                    "# Wait until child has entered its own netns\n"
                    "host_ns = os.readlink('/proc/self/ns/net')\n"
                    "for _ in range(50):\n"
                    "    try:\n"
                    "        if os.readlink(f'/proc/{cproc.pid}/ns/net') != host_ns:\n"
                    "            break\n"
                    "    except OSError:\n"
                    "        pass\n"
                    "    time.sleep(0.05)\n"
                    "run(['ip', 'link', 'add', 'veth-s', 'type', 'veth', 'peer', 'name', 'veth-c'])\n"
                    "run(['ip', 'link', 'set', 'veth-c', 'netns', str(cproc.pid)])\n"
                    "run(['ip', 'addr', 'add', '10.200.99.2/24', 'dev', 'veth-s'])\n"
                    "run(['ip', 'addr', 'add', 'fd00:200:99::2/64', 'dev', 'veth-s', 'nodad'])\n"
                    "run(['ip', 'link', 'set', 'veth-s', 'up'])\n"
                    "run(['nsenter', '-t', str(cproc.pid), '-n', 'ip', 'addr', 'add', '10.200.99.1/24', 'dev', 'veth-c'])\n"
                    "run(['nsenter', '-t', str(cproc.pid), '-n', 'ip', 'addr', 'add', 'fd00:200:99::1/64', 'dev', 'veth-c', 'nodad'])\n"
                    "run(['nsenter', '-t', str(cproc.pid), '-n', 'ip', 'link', 'set', 'veth-c', 'up'])\n"
                    "for _ in range(100):\n"
                    "    if os.path.exists(ctrl + '.ready'): break\n"
                    "    time.sleep(0.05)\n"
                    "open(port_file, 'w').write('port 2223\\n')\n"
                    "ref = subprocess.run([sh, 'refresh'], capture_output=True, text=True, check=True)\n"
                    "print('REFRESH:', ref.stdout.strip())\n"
                    "open(ctrl + '.switched', 'w').write('1')\n"
                    "out, err = cproc.communicate(timeout=15)\n"
                    "print(out.strip())\n"
                    "if err.strip(): print('CLIENT_ERR:', err.strip(), file=sys.stderr)\n"
                    "sys.exit(cproc.returncode)\n"
                )
                res = ns(
                    f"FAKE_SSHD_PORT={shlex.quote(str(port_file))} "
                    f"LOAM_INBOUND_LOCK={shlex.quote(str(tmp / 'veth.lock'))} "
                    f"python3 {shlex.quote(str(veth_probe))} {shlex.quote(str(sh))} {shlex.quote(str(port_file))}",
                    timeout_s=30.0,
                )
                check("live veth netns: 2222->2223 lets IPv4/IPv6 through, keeps established & 22, closes 2222, blocks 9999",
                      res.returncode == 0
                      and "RESULT before=(True,False,False,False) after=(True,True,True,False,True,False)" in res.stdout,
                      (res.stdout + " " + res.stderr).strip()[-300:])

            # Live malformed chain recovery (missing trailing DROP): swaps cleanly via -NEW with no leftover chain.
            (fake / "sshd").write_text("#!/bin/sh\necho 'port 2222'\n")
            (fake / "sshd").chmod(0o755)
            res = ns(
                f"{sh} >/dev/null"
                f" && iptables -D {dep.INBOUND_CHAIN} -j DROP"
                f" && {sh} refresh"
                f" && iptables -S INPUT && iptables -S {dep.INBOUND_CHAIN}"
                f" && (! iptables -S {dep.INBOUND_CHAIN}-NEW 2>/dev/null)"
            )
            check("live: malformed chain recovered cleanly with no leftover temp chain",
                  res.returncode == 0
                  and f"-A {dep.INBOUND_CHAIN} -j DROP" in res.stdout
                  and res.stdout.count(f"-A INPUT -j {dep.INBOUND_CHAIN}") == 1,
                  res.stdout[-240:])

            # Live kernel test with real /usr/sbin/sshd (main daemon on 2222 + manual `sshd -p 2223`)
            # and a real `ssh -R 0.0.0.0:9090:127.0.0.1:80` session (GatewayPorts yes) inside unshare -n.
            real_ssh = shutil.which("ssh")
            real_keygen = shutil.which("ssh-keygen")
            if real_sshd and real_ssh and real_keygen:
                rssh_dir = tmp / "realssh"
                rssh_dir.mkdir()
                subprocess.run([real_keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(rssh_dir / "host_key")], check=True)
                subprocess.run([real_keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(rssh_dir / "id_ed25519")], check=True)
                shutil.copy2(rssh_dir / "id_ed25519.pub", rssh_dir / "authorized_keys")
                rssh_cfg = rssh_dir / "sshd_config"
                rssh_cfg.write_text(
                    f"Port 2222\n"
                    f"HostKey {rssh_dir / 'host_key'}\n"
                    f"AuthorizedKeysFile {rssh_dir / 'authorized_keys'}\n"
                    f"PidFile {rssh_dir / 'sshd.pid'}\n"
                    "PermitRootLogin yes\n"
                    "GatewayPorts yes\n"
                    "AllowTcpForwarding yes\n"
                    "StrictModes no\n"
                )
                (fake / "sshd").write_text(f"#!/bin/sh\nexec {shlex.quote(real_sshd)} -f {shlex.quote(str(rssh_cfg))} \"$@\"\n")
                (fake / "sshd").chmod(0o755)
                (fake / "ss").unlink(missing_ok=True)  # use real host ss!
                (fake / "systemctl").write_text(systemctl_show_stub(
                    show_block("ssh.socket", active="inactive", unit_file="disabled", wanted="",
                               listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
                ))
                (fake / "systemctl").chmod(0o755)
                res = ns(
                    f"ip link set lo up"
                    f" && {shlex.quote(real_sshd)} -D -f {shlex.quote(str(rssh_cfg))} &"
                    f" D1=$!"
                    f" && {shlex.quote(real_sshd)} -f {shlex.quote(str(rssh_cfg))} -p 2223 -o PidFile={shlex.quote(str(rssh_dir / 'sshd2.pid'))}"
                    f" && sleep 0.4"
                    f" && {shlex.quote(real_ssh)} -f -N -i {shlex.quote(str(rssh_dir / 'id_ed25519'))}"
                    f"   -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
                    f"   -R 0.0.0.0:9090:127.0.0.1:80 -R 127.0.0.1:9091:127.0.0.1:80 -p 2222 root@127.0.0.1"
                    f" && sleep 0.4"
                    f" && {sh} >/dev/null"
                    f" && {sh} refresh"
                    f" && echo '===CHAIN===' && iptables -S {dep.INBOUND_CHAIN} && ip6tables -S {dep.INBOUND_CHAIN};"
                    f" kill $D1 $(cat {shlex.quote(str(rssh_dir / 'sshd2.pid'))} 2>/dev/null) 2>/dev/null || true",
                    timeout_s=25.0,
                )
                chain_out = res.stdout.split("===CHAIN===")[1] if "===CHAIN===" in res.stdout else ""
                check("live real sshd + ssh -R: opens daemons 2222 & manual -p 2223, never opens 9090/9091",
                      res.returncode == 0
                      and chain_out.count("--dport 2222 -j ACCEPT") == 2
                      and chain_out.count("--dport 2223 -j ACCEPT") == 2
                      and "--dport 9090" not in chain_out
                      and "--dport 9091" not in chain_out,
                      (res.stdout + " " + res.stderr).strip()[-350:])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
finally:
    dep.lc.get = real_get

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
