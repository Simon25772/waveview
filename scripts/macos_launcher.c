#include <errno.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

/* Launch the interpreter shipped next to this executable, including after relocation. */
int main(int argc, char **argv) {
    uint32_t length = 0;
    _NSGetExecutablePath(NULL, &length);
    char *path = malloc(length);
    if (!path || _NSGetExecutablePath(path, &length) != 0) return 1;
    char *absolute = realpath(path, NULL);
    if (!absolute) { perror("Waveform Studio"); return 1; }
    char *macos = dirname(absolute);
    char *runtime, *program;
    if (asprintf(&runtime, "%s/../Resources/runtime/bin/python3", macos) < 0 ||
        asprintf(&program, "%s/../Resources/waveview.py", macos) < 0) return 1;
    char **args = calloc((size_t)argc + 3, sizeof(*args));
    if (!args) return 1;
    args[0] = runtime;
    args[1] = "-EsB";
    args[2] = program;
    for (int i = 1; i < argc; ++i) args[i + 2] = argv[i];
    execv(runtime, args);
    perror(runtime);
    return 1;
}
