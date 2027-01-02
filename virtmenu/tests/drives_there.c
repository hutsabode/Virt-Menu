/* The helper's part that gives out files, alone, for test_drives.py: SFTP over standard input. Usage: drives_there LEVEL, with HOME set to the folder that is "Home". */
#include "../helper/drives.c"
void note(const char *format, ...) { (void)format; }
void show_drives(uint32_t state, uint32_t what) { (void)state; (void)what; }
int show_places(struct place *to, int most) { (void)to; (void)most; return 0; }
intptr_t far_call(int drives) { (void)drives; return -1; }
int far_answered(intptr_t s) { (void)s; return 0; }
void drives_window_start(void) {}
int main(int argc, char **argv)
{
    level = argc > 1 ? (uint32_t)atoi(argv[1]) : DRIVES_LOOK;
    serve(0);
    return 0;
}
