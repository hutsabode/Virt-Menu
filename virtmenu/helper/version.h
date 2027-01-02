/* The version of the helper itself. Virt Menu and All Shot ship the same file, so raise this with every change. */
#ifdef _WIN32
#define HELPER_NUMBERS 2,34,0,0
#define HELPER_VERSION "2.34.0"
#else                                           /* 2.6.2 to 2.6.5, 2.15.0, 2.27.0 and 2.29.0 changed nothing for Windows, and 2.11.0 to 2.13.0, 2.16.0, 2.23.0 and 2.24.0 nothing for Linux, so there were no such files for them */
/* The Linux file of 2.34.0 was built once more with the pair of sockets for NetBSD, see show_linux.c. In Linux it does the same as before, so the number stays and nobody has to update a VM for nothing */
#define HELPER_VERSION "2.34.0"
#endif
#define HELPER_MARK "VM-PICTURE-HELPER "        /* in the file before the version, so that a copy can be recognized */
