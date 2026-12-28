/* The version of the helper itself. Virt Menu and All Shot ship the same file, so raise this with every change. */
#ifdef _WIN32
#define HELPER_NUMBERS 2,6,1,0
#define HELPER_VERSION "2.6.1"
#else                                           /* Linux is ahead: 2.6.2 to 2.6.4 changed nothing for Windows, whose file stays as it is */
#define HELPER_VERSION "2.6.4"
#endif
#define HELPER_MARK "VM-PICTURE-HELPER "        /* in the file before the version, so that a copy can be recognized */
