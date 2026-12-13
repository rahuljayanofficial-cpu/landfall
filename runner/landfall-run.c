/*
 * landfall-run: run one test program on a QNX 8.0 target and end it if it hangs.
 *
 * The deadline is a QNX timer that delivers a pulse to this process's own
 * channel, and a waiter thread delivers a second pulse when the test exits.
 * The main thread blocks in MsgReceive() and acts on whichever pulse arrives
 * first: a hung test is ended on the target by the timer, with its whole
 * process group, never left to the host's patience.
 *
 * Usage:  landfall-run [-t seconds] [-n name] -- program [args...]
 * The test's own output passes straight through; the last line is
 *   LANDFALL-RESULT name=<name> status=<pass|fail|crash|hung|error> code=<n> signal=<n>
 */
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

enum { PULSE_EXITED = _PULSE_CODE_MINAVAIL, PULSE_DEADLINE };

static int coid = -1;
static pid_t child = -1;
static int child_status;

static void *waiter(void *arg)
{
    (void)arg;
    while (waitpid(child, &child_status, 0) == -1 && errno == EINTR) {
    }
    MsgSendPulse(coid, -1, PULSE_EXITED, 0);
    return NULL;
}

static int result(const char *name, const char *status, int code, int sig, int rc)
{
    printf("LANDFALL-RESULT name=%s status=%s code=%d signal=%d\n", name, status, code, sig);
    fflush(stdout);
    return rc;
}

int main(int argc, char *argv[])
{
    int seconds = 120, i = 1;
    const char *name = "test";

    for (; i < argc; i++) {
        if (!strcmp(argv[i], "-t") && i + 1 < argc) {
            seconds = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "-n") && i + 1 < argc) {
            name = argv[++i];
        } else {
            if (!strcmp(argv[i], "--")) {
                i++;
            }
            break;
        }
    }
    if (i >= argc || seconds <= 0) {
        fprintf(stderr, "usage: landfall-run [-t seconds] [-n name] -- program [args...]\n");
        return 2;
    }

    int chid = ChannelCreate(_NTO_CHF_PRIVATE);
    if (chid == -1) {
        perror("landfall-run: ChannelCreate");
        return result(name, "error", -1, 0, 2);
    }
    coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        perror("landfall-run: ConnectAttach");
        return result(name, "error", -1, 0, 2);
    }

    /* The test gets its own process group, so a hang ends everything it started. */
    posix_spawnattr_t attr;
    posix_spawnattr_init(&attr);
    posix_spawnattr_setpgroup(&attr, 0);
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETPGROUP);
    int err = posix_spawnp(&child, argv[i], NULL, &attr, &argv[i], environ);
    posix_spawnattr_destroy(&attr);
    if (err != 0) {
        fprintf(stderr, "landfall-run: cannot start %s: %s\n", argv[i], strerror(err));
        return result(name, "error", 127, 0, 127);
    }

    pthread_t tid;
    if (pthread_create(&tid, NULL, waiter, NULL) != 0) {
        kill(-child, SIGKILL);
        return result(name, "error", -1, 0, 2);
    }

    struct sigevent ev;
    SIGEV_PULSE_INIT(&ev, coid, SIGEV_PULSE_PRIO_INHERIT, PULSE_DEADLINE, 0);
    timer_t timer;
    if (timer_create(CLOCK_MONOTONIC, &ev, &timer) == -1) {
        perror("landfall-run: timer_create");
        kill(-child, SIGKILL);
        pthread_join(tid, NULL);
        return result(name, "error", -1, 0, 2);
    }
    struct itimerspec its = { .it_value = { .tv_sec = seconds } };
    timer_settime(timer, 0, &its, NULL);

    int hung = 0;
    for (;;) {
        struct _pulse pulse;
        int rcvid = MsgReceive(chid, &pulse, sizeof pulse, NULL);
        if (rcvid == -1) {
            if (errno == EINTR) {
                continue;
            }
            perror("landfall-run: MsgReceive");
            kill(-child, SIGKILL);
            break;
        }
        if (rcvid != 0) {               /* only pulses belong on this channel */
            MsgError(rcvid, ENOSYS);
            continue;
        }
        if (pulse.code == PULSE_DEADLINE && !hung) {
            hung = 1;
            kill(-child, SIGKILL);
        } else if (pulse.code == PULSE_EXITED) {
            break;
        }
    }
    kill(-child, SIGKILL);              /* whatever the test left running in its process group ends with it */
    timer_delete(timer);
    pthread_join(tid, NULL);

    if (hung) {
        return result(name, "hung", -1, SIGKILL, 124);
    }
    if (WIFEXITED(child_status)) {
        int code = WEXITSTATUS(child_status);
        return result(name, code == 0 ? "pass" : "fail", code, 0, code);
    }
    if (WIFSIGNALED(child_status)) {
        int sig = WTERMSIG(child_status);
        return result(name, "crash", -1, sig, 128 + sig);
    }
    return result(name, "error", -1, 0, 2);
}
