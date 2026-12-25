/* The program inside Listlark.app: it runs `listlark open` with the Python that came along for this kind of Mac.
 *
 * Nothing is written inside the app: macOS checks that it is as it was made. `packaging/build.py` compiles it. */

#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#if defined(__arm64__)
#define PYTHON "python-arm64"
#else
#define PYTHON "python-x86_64"
#endif

int main(void) {
    char found[PATH_MAX], here[PATH_MAX], app[PATH_MAX], python[PATH_MAX];
    uint32_t size = sizeof found;

    if (_NSGetExecutablePath(found, &size) == 0 && realpath(found, here) != NULL) {
        char *contents = dirname(dirname(here));        /* …/Listlark.app/Contents/MacOS/Listlark */
        int a = snprintf(app, sizeof app, "%s/Resources/app", contents);
        int b = snprintf(python, sizeof python, "%s/Resources/%s/bin/python3", contents, PYTHON);
        if (a > 0 && a < (int)sizeof app && b > 0 && b < (int)sizeof python && chdir(app) == 0) {
            unsetenv("PYTHONHOME");
            unsetenv("PYTHONPATH");
            setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
            execl(python, python, "-s", "-m", "listlark", "open", (char *)NULL);
        }
    }
    execl("/usr/bin/osascript", "osascript", "-e",
          "display alert \"Listlark\" message \"This copy of Listlark is damaged. Please download it again.\" as critical",
          (char *)NULL);
    return 1;
}
