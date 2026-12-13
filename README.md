# Landfall

Landfall turns a Linux C or C++ library into a QNX 8.0 port, and only the library's own tests,
run on a QNX 8.0 target, can accept a patch.

Give it a git URL. Landfall:

1. **Freezes the test list** from the project's own test target (`make -n check`, `test`, `tests`, ...)
   before anything is changed, and keeps its sha256 (`landfall/discover.py`).
2. **Cross-builds** with the QNX SDP 8.0 compilers (`qcc -Vgcc_ntox86_64`).
3. **Fixes build errors with named rules**, one small commit each (`landfall/rules.py`). A rule acts only
   on evidence read from the SDP: a library that is absent, a symbol that `libc.so` really exports, or the
   values `<sys/platform.h>` really accepts. An error that no rule covers is reported, never guessed at.
4. **Runs every frozen test on the QNX target** over ssh, each under `landfall-run`
   (`runner/landfall-run.c`). That's a small QNX program: a timer delivers a pulse to its channel at
   the deadline, a waiter thread delivers another when the test exits, and `MsgReceive()` acts on
   whichever comes first. A hung test and its whole process group are killed on the target.
5. **Applies the rule:** a patch stays only if no test that passed before it fails after it. No patch may
   change the frozen test list.
6. **Writes the port:** the patches, `build-qnx.sh`, the frozen list, `results.json`, and a README with the
   target's results. If the port is blocked, it names the calls and tests still blocking.

## Example: libnmea (GPS NMEA 0183 parser), on QNX 8.0 in QEMU

`examples/libnmea/` is Landfall's output for https://github.com/jacketizer/libnmea (MIT):

- It froze 3 tests from `make check`: `utests`, `utests-parse`, `utests-nmea`.
- Build 1 failed with `cannot find -ldl`, and rule `R001 link-libc-dl` fixed it.
- Build 2 failed with `#error This version of XOPEN_SOURCE is not supported` (QNX's `<sys/platform.h>`),
  and rule `R004 xopen-source-value` fixed it.
- Build 3 passed.
- On the target: 2 tests passed and 1 failed. `utests-parse` fails at its own assertion
  `pos->minutes should be 11.12`. The test is reported as failing, not changed.
- Patches: 2 applied, 2 kept, 0 rejected.

## Run it

You need Python 3.10+ (standard library only), git, an ssh client, the QNX SDP 8.0, and a QNX 8.0 target
reachable over ssh as root. A QEMU image made with `mkqnximage` works.

```sh
python -m landfall port https://github.com/jacketizer/libnmea.git \
    --sdp /path/to/qnx800 --host 127.0.0.1 --ssh-port 22 --key ~/.ssh/qnx_target_key --work landfall-work
```

The port is written to `landfall-work/<name>/port/`, and the logs to `landfall-work/<name>/logs/`.

## Where QNX 8.0 is used

| What | Where |
|---|---|
| Cross build with SDP 8.0 `qcc`/`q++` | `landfall/sdp.py` (`SDP.make_vars`, `SDP.cc`) |
| Rules from SDP evidence (`nto*-nm -D` on `libc.so`, `<sys/platform.h>`) | `landfall/rules.py` (`LibcProvides`, `XopenSourceValue`) |
| Test runner on the target: `ChannelCreate`, `ConnectAttach`, `timer_create` with `SIGEV_PULSE_INIT`, `MsgReceive`, `MsgSendPulse` | `runner/landfall-run.c` |
| Tests run over ssh on QNX 8.0 (`uname`: `QNX ... 8.0.0 ... x86_64`) | `landfall/target.py`, `examples/libnmea/target-tests.log` |

Landfall measures only the ported library's own tests (pass, fail, crash, hang). It never times or rates QNX itself.

## Licence

MIT, see `LICENSE`. Generated patches in `examples/` carry the upstream project's licence.
