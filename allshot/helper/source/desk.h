/* See desk.c. */
struct desk_part {
    double x, y, w, h;               /* the monitor on the computer that shows it */
    double wide, high;               /* the size of the VM's own one, in the units of its desktop */
    double at_x, at_y;               /* the result: where that goes. It can be below zero */
    int done;
};
void desk_lay_out(struct desk_part *part, int n);
