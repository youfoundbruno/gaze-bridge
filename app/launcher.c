/* Gaze Bridge.app main executable.
   Starts the bundled Python (Contents/Resources/python) running
   gazebridge.tracker as a child process. Because the app spawns it, macOS
   attributes camera, microphone, Accessibility and Screen Recording access to
   "Gaze Bridge" itself. With --mcp it becomes the MCP server instead, talking
   to the AI tool that started it over stdin/stdout. Opened from the downloaded disk
   image, it installs itself instead (installer.m). Output otherwise goes to ~/.gaze-bridge/gaze-bridge.log. */
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include "installer.h"

extern char **environ;
static pid_t child = 0;

static void forward(int sig) { if (child > 0) kill(child, sig); }

int main(int argc, char **argv) {
    char exe[PATH_MAX], real[PATH_MAX];
    uint32_t n = sizeof exe;
    if (_NSGetExecutablePath(exe, &n) != 0 || !realpath(exe, real)) return 1;
    char contents[PATH_MAX], bundle[PATH_MAX];
    strlcpy(contents, real, sizeof contents);
    for (int up = 0; up < 2; up++) { char *s = strrchr(contents, '/'); if (s) *s = 0; }  /* .../Contents */
    strlcpy(bundle, contents, sizeof bundle);
    { char *s = strrchr(bundle, '/'); if (s) *s = 0; }                                   /* .../Gaze Bridge.app */

    int mcp_server = argc > 1 && strcmp(argv[1], "--mcp") == 0;
    if (!mcp_server && (install_from_disk_image(bundle) || already_running(bundle))) return 0;

    char home[PATH_MAX], py[PATH_MAX], app[PATH_MAX], logdir[PATH_MAX], logf[PATH_MAX];
    snprintf(home, sizeof home, "%s/Resources/python", contents);
    snprintf(py, sizeof py, "%s/Resources/Python.app/Contents/MacOS/Python", home);
    snprintf(app, sizeof app, "%s/Resources/app", contents);
    const char *h = getenv("HOME");
    snprintf(logdir, sizeof logdir, "%s/.gaze-bridge", h ? h : "/tmp");
    snprintf(logf, sizeof logf, "%s/gaze-bridge.log", logdir);
    mkdir(logdir, 0700);

    setenv("PYTHONHOME", home, 1);
    setenv("PYTHONPATH", app, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONUNBUFFERED", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);       /* keep the signed bundle unchanged */
    setenv("GAZE_BRIDGE_APP", bundle, 1);
    /* Tcl/Tk otherwise looks in /Library/Frameworks/Python.framework, which only exists
       on Macs with python.org's Python installed */
    char tcl[PATH_MAX], tk[PATH_MAX];
    snprintf(tcl, sizeof tcl, "%s/lib/tcl8.6", home);
    snprintf(tk, sizeof tk, "%s/lib/tk8.6", home);
    setenv("TCL_LIBRARY", tcl, 1);
    setenv("TK_LIBRARY", tk, 1);
    unsetenv("PYTHONEXECUTABLE");
    unsetenv("__PYVENV_LAUNCHER__");
    const char *path = getenv("PATH");
    char newpath[4096];
    snprintf(newpath, sizeof newpath, "/opt/homebrew/bin:/usr/local/bin:%s", path ? path : "/usr/bin:/bin");
    setenv("PATH", newpath, 1);
    chdir(app);

    if (mcp_server) {
        char *mcp[] = { py, "-m", "gazebridge.mcp_server", NULL };
        execv(py, mcp);
        perror("exec");
        return 1;
    }

    char *args[64];
    int k = 0;
    args[k++] = py; args[k++] = "-m"; args[k++] = "gazebridge.tracker"; args[k++] = "-v";
    for (int i = 1; i < argc && k < 62; i++)
        if (strncmp(argv[i], "-psn_", 5) != 0) args[k++] = argv[i];
    args[k] = NULL;

    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 0, "/dev/null", O_RDONLY, 0);
    posix_spawn_file_actions_addopen(&fa, 1, logf, O_WRONLY | O_CREAT | O_APPEND, 0600);
    posix_spawn_file_actions_adddup2(&fa, 1, 2);

    signal(SIGTERM, forward); signal(SIGINT, forward); signal(SIGHUP, forward);
    if (posix_spawn(&child, py, &fa, NULL, args, environ) != 0) { perror("spawn"); return 1; }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {}
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
