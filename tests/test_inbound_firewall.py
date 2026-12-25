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
    lines = script.splitlines()

    def at(text: str) -> int:
        return next((i for i, x in enumerate(lines) if text in x), -1)

    check("render: established accepted before any port rule",
          0 < at("--ctstate ESTABLISHED,RELATED -j ACCEPT") < at("--dport \"$P\" -j ACCEPT"))
    check("render: the chain ends by dropping", at("$T -A $CHAIN -j DROP") > at("--dport \"$P\""))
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
    check("generated() carries both, script executable",
          dep.INBOUND_FIREWALL_SCRIPT in dep.generated() and dep.INBOUND_FIREWALL_UNIT in dep.generated()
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

    def run_stubbed(
        *,
        systemctl_body: str | None = "#!/bin/sh\nexit 3\n",
        sshd_out: str = "port 22\n",
        ss_out: str = "",
        ufw_out: str = "Status: inactive\n",
        script_text: str = script,
        timeout_s: float = 20.0,
    ) -> tuple[subprocess.CompletedProcess, dict[str, set[int]], dict[str, set[int]], float]:
        tmp = Path(tempfile.mkdtemp(prefix="inbound-fw-stub-"))
        try:
            fake = tmp / "bin"
            fake.mkdir()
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
                    env={"PATH": run_path},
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
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
finally:
    dep.lc.get = real_get

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
