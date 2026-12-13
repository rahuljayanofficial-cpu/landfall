"""The QNX SDP 8.0 toolchain, set up the way qnxsdp-env.bat / qnxsdp-env.sh set it."""
import os
import subprocess

VARIANTS = {"x86_64": "gcc_ntox86_64", "aarch64le": "gcc_ntoaarch64le"}


class SDP:
    def __init__(self, base, arch="x86_64"):
        if arch not in VARIANTS:
            raise SystemExit("unknown target architecture %r (use x86_64 or aarch64le)" % arch)
        self.base = os.path.abspath(base).replace("\\", "/")
        self.host = "%s/host/%s/x86_64" % (self.base, "win64" if os.name == "nt" else "linux")
        self.target = "%s/target/qnx" % self.base
        if not os.path.isdir(self.host) or not os.path.isdir(self.target):
            raise SystemExit("no QNX SDP 8.0 at %s (expected host/ and target/qnx/ inside it)" % self.base)
        self.arch = arch
        self.variant = VARIANTS[arch]
        self.env = self._env()
        self._exports = {}

    def _env(self):
        env = dict(os.environ)
        cfg = env.get("QNX_CONFIGURATION_EXCLUSIVE") or os.path.join(os.path.expanduser("~"), ".qnx")
        cfg = cfg.replace("\\", "/")
        env.update(QNX_BASE=self.base, QNX_HOST=self.host, QNX_TARGET=self.target,
                   QNX_CONFIGURATION_EXCLUSIVE=cfg, QNX_CONFIGURATION=cfg,
                   MAKEFLAGS="-I%s/usr/include" % self.target, PYTHONDONTWRITEBYTECODE="1")
        env["PATH"] = os.pathsep.join(["%s/usr/bin" % self.host, "%s/host/common/bin" % self.base, env.get("PATH", "")])
        return env

    def tool(self, name):
        """Full path of a host tool shipped with the SDP (make, sh, nto*-nm, ...)."""
        return "%s/usr/bin/%s%s" % (self.host, name, ".exe" if os.name == "nt" else "")

    @property
    def cc(self):
        return "qcc -V%s" % self.variant

    @property
    def make_vars(self):
        """Variables given on the make command line, so they override the project's own CC=gcc."""
        nto = "nto" + self.arch
        return ["CC=%s" % self.cc, "CXX=q++ -V%s_cxx" % self.variant, "AR=%s-ar" % nto,
                "RANLIB=%s-ranlib" % nto, "OBJCOPY=%s-objcopy" % nto, "STRIP=%s-strip" % nto]

    def run(self, argv, cwd, extra_env=None, timeout=1800):
        env = dict(self.env)
        env.update(extra_env or {})
        p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, errors="replace", timeout=timeout)
        return p.returncode, p.stdout + p.stderr

    def exports(self, lib):
        """Symbols a target library really defines, read from the SDP with nto*-nm (no guessing)."""
        if lib not in self._exports:
            names = set()
            for d in ("%s/%s/lib" % (self.target, self.arch), "%s/%s/usr/lib" % (self.target, self.arch)):
                path = "%s/%s.so" % (d, lib)
                if os.path.exists(path):
                    rc, out = self.run([self.tool("nto%s-nm" % self.arch), "-D", "--defined-only", path], cwd=d)
                    # versioned symbols print as name@@libsocket.so.4: keep the name
                    names |= {line.split()[-1].split("@")[0] for line in out.splitlines() if line.strip()}
            self._exports[lib] = names
        return self._exports[lib]

    def has_library(self, name):
        for d in ("%s/%s/lib" % (self.target, self.arch), "%s/%s/usr/lib" % (self.target, self.arch)):
            if any(os.path.exists("%s/lib%s.%s" % (d, name, ext)) for ext in ("so", "a")):
                return True
        return False

    def describe(self):
        rc, out = self.run([self.tool("nto%s-gcc" % self.arch), "-dumpfullversion"], cwd=self.base)
        return "QNX SDP 8.0 (%s), qcc -V%s, gcc %s" % (os.path.basename(self.base), self.variant, out.strip() or "?")
