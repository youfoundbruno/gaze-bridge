/* Double-clicked inside the download's disk image: copies the app to Applications,
   opens that copy and ejects the disk. Returns 0 at once when the app is anywhere else,
   1 when it handled this launch (installed, or said why it couldn't). */
int install_from_disk_image(const char *bundle);

/* Opened while it's running: says where to find it and returns 1 (then just quit). */
int already_running(const char *bundle);
