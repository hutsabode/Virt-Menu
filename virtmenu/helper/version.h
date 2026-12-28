/* The version of the helper itself. Virt Menu and All Shot ship the same file, so raise this with every change. */
#ifdef _WIN32
#define HELPER_NUMBERS 2,13,0,0
#define HELPER_VERSION "2.13.0"
#else                                           /* 2.6.2 to 2.6.5 changed nothing for Windows, and 2.11.0 to 2.13.0 nothing for Linux, so there were no such files for them */
#define HELPER_VERSION "2.10.0"
#endif
#define HELPER_MARK "VM-PICTURE-HELPER "        /* in the file before the version, so that a copy can be recognized */
