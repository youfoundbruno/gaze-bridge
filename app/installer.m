/* The installer behind "Double-click the eye to install". See installer.h.

   The copy is made under a temporary name and only then swapped in, so a failed install
   never leaves half an app, and a version that was already there goes to the Trash. */
#import <AppKit/AppKit.h>
#import <QuartzCore/QuartzCore.h>
#include <copyfile.h>
#include <fts.h>
#include <libproc.h>
#include <signal.h>
#include <spawn.h>
#include <sys/mount.h>
#include <sys/xattr.h>
#include "installer.h"

extern char **environ;
static NSString *const APP = @"Gaze Bridge.app";
static NSString *const ENGINE = @"/Gaze Bridge.app/Contents/MacOS/Gaze Bridge";

static NSString *say(NSString *en, NSString *pt) {
    return [NSLocale.preferredLanguages.firstObject hasPrefix:@"pt"] ? pt : en;
}

/* --- finding out where we are -------------------------------------------------------- */

/* The mounted Gaze Bridge disk this app is on, or nil. macOS may run a fresh download from
   a hidden read-only mirror ("translocation"); its mount entry names the real place. */
static NSString *disk_image(const char *bundle) {
    struct statfs fs;
    if (statfs(bundle, &fs) != 0 || !(fs.f_flags & MNT_RDONLY)) return nil;
    if (strcmp(fs.f_fstypename, "nullfs") == 0) {
        char real[MAXPATHLEN];
        strlcpy(real, fs.f_mntfromname, sizeof real);
        if (statfs(real, &fs) != 0 || !(fs.f_flags & MNT_RDONLY)) return nil;
    }
    return strncmp(fs.f_mntonname, "/Volumes/Gaze Bridge", 20) == 0 ? @(fs.f_mntonname) : nil;
}

/* --- copying -------------------------------------------------------------------------- */

typedef struct { int64_t total, done; void (^progress)(double); } Copy;

static int on_copy(int what, int stage, copyfile_state_t state, const char *src, const char *dst, void *ctx) {
    (void)state;
    Copy *c = ctx;
    if (stage == COPYFILE_ERR) return COPYFILE_QUIT;
    BOOL file = what == COPYFILE_RECURSE_FILE && stage == COPYFILE_FINISH;
    /* macOS has already checked this app and the person chose to open it, so the installed
       copy isn't a download waiting for that question again */
    if (file || (what == COPYFILE_RECURSE_DIR_CLEANUP && stage == COPYFILE_FINISH))
        removexattr(dst, "com.apple.quarantine", XATTR_NOFOLLOW);
    struct stat st;
    if (file && lstat(src, &st) == 0) {
        c->done += st.st_size;
        if (c->total > 0) c->progress(MIN(1.0, (double)c->done / c->total));
    }
    return COPYFILE_CONTINUE;
}

static int64_t size_of(const char *path) {
    char *paths[] = { (char *)path, NULL };
    FTS *walk = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    int64_t total = 0;
    for (FTSENT *e; walk && (e = fts_read(walk));)
        if (e->fts_info == FTS_F || e->fts_info == FTS_SL) total += e->fts_statp->st_size;
    if (walk) fts_close(walk);
    return total;
}

/* Stops other running copies, so the new one can take over their camera and port. */
static void quit_running(void) {
    pid_t pids[8192];
    for (int tries = 0; tries < 30; tries++) {
        int n = proc_listallpids(pids, sizeof pids), alive = 0;
        for (int i = 0; i < n; i++) {
            char path[PROC_PIDPATHINFO_MAXSIZE];
            if (pids[i] == getpid() || proc_pidpath(pids[i], path, sizeof path) <= 0) continue;
            if (![@(path) ?: @"" hasSuffix:ENGINE]) continue;
            if (tries >= 20) {                /* stuck: its Python too, which holds the camera and port */
                pid_t kids[64];
                int k = proc_listchildpids(pids[i], kids, sizeof kids);
                for (int j = 0; j < k && j < 64; j++) kill(kids[j], SIGKILL);
            }
            if (kill(pids[i], tries < 20 ? SIGTERM : SIGKILL) == 0) alive++;
        }
        if (!alive) return;
        usleep(200000);
    }
}

/* Is this copy of the app running already, in this account? */
static BOOL is_running(NSString *app) {
    pid_t pids[8192];
    NSString *engine = [app stringByAppendingPathComponent:@"Contents/MacOS/Gaze Bridge"];
    int n = proc_listallpids(pids, sizeof pids);
    for (int i = 0; i < n; i++) {
        char path[PROC_PIDPATHINFO_MAXSIZE];
        struct proc_bsdshortinfo who;
        if (pids[i] != getpid() && proc_pidpath(pids[i], path, sizeof path) > 0 && [@(path) ?: @"" isEqualToString:engine] &&
            proc_pidinfo(pids[i], PROC_PIDT_SHORTBSDINFO, 0, &who, sizeof who) == sizeof who && who.pbsi_uid == getuid()) return YES;
    }
    return NO;
}

/* Puts the app at `bundle` into `folder`. Returns nil, or what went wrong. */
static NSString *install(const char *bundle, NSString *folder, void (^progress)(double)) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *target = [folder stringByAppendingPathComponent:APP];
    NSString *draft = [folder stringByAppendingPathComponent:@".Gaze Bridge installing.app"];
    [fm createDirectoryAtPath:folder withIntermediateDirectories:YES attributes:nil error:nil];
    [fm removeItemAtPath:draft error:nil];                       /* left by an interrupted install */

    int64_t total = size_of(bundle), room = 0;
    struct statfs fs;
    if (statfs(folder.fileSystemRepresentation, &fs) == 0) room = (int64_t)fs.f_bavail * fs.f_bsize;
    int64_t need = total + total / 8 + 200000000;
    if (room < need)
        return [NSString stringWithFormat:say(@"Free up %@ on your Mac, then try again.",
                                              @"Liberte %@ no seu Mac e tente de novo."),
                [NSByteCountFormatter stringFromByteCount:need - room countStyle:NSByteCountFormatterCountStyleFile]];

    Copy c = { total, 0, progress };
    copyfile_state_t state = copyfile_state_alloc();
    copyfile_state_set(state, COPYFILE_STATE_STATUS_CB, on_copy);
    copyfile_state_set(state, COPYFILE_STATE_STATUS_CTX, &c);
    int failed = copyfile(bundle, draft.fileSystemRepresentation, state,
                          COPYFILE_ALL | COPYFILE_RECURSIVE | COPYFILE_NOFOLLOW);
    copyfile_state_free(state);
    NSString *drag = say(@"Drag the eye to Applications instead.", @"Arraste o olho para Aplicações.");
    if (failed) { [fm removeItemAtPath:draft error:nil]; return drag; }

    quit_running();
    NSURL *old = nil;
    BOOL had = [fm fileExistsAtPath:target];
    if (had &&
        ![fm trashItemAtURL:[NSURL fileURLWithPath:target] resultingItemURL:&old error:nil]) {
        [fm removeItemAtPath:draft error:nil];
        return drag;
    }
    if (![fm moveItemAtPath:draft toPath:target error:nil]) {
        if (old) [fm moveItemAtURL:old toURL:[NSURL fileURLWithPath:target] error:nil];
        [fm removeItemAtPath:draft error:nil];
        return drag;
    }
    /* Not an update: a first install, or the app had been deleted. Settings and calibration
       stay in the home folder, but the welcome guide shows again. */
    if (!had) {
        unlink([NSHomeDirectory() stringByAppendingPathComponent:@".gaze-bridge/onboarded"].fileSystemRepresentation);
        unlink([NSHomeDirectory() stringByAppendingPathComponent:@".gaze-bridge/guide.json"].fileSystemRepresentation);
    }
    return nil;
}

/* --- the window ----------------------------------------------------------------------- */

@interface InstallWindow : NSWindow
@end
@implementation InstallWindow
- (BOOL)canBecomeKeyWindow { return YES; }
@end

@interface Installer : NSObject <NSApplicationDelegate>
@property NSString *bundle, *disk;       /* no disk: the installed app, opened while it's running */
@property NSWindow *window;
@property CAShapeLayer *ring;
@property NSTextField *title, *note;
@property NSButton *close;
@end

@implementation Installer

- (NSTextField *)text:(NSString *)s size:(CGFloat)size weight:(NSFontWeight)w frame:(NSRect)f {
    NSTextField *t = [NSTextField wrappingLabelWithString:s];
    t.font = [NSFont systemFontOfSize:size weight:w];
    t.textColor = NSColor.whiteColor;
    t.selectable = NO;
    t.frame = f;
    [self.window.contentView addSubview:t];
    return t;
}

- (void)show {
    NSRect r = NSMakeRect(0, 0, 440, 168);
    self.window = [[InstallWindow alloc] initWithContentRect:r styleMask:NSWindowStyleMaskBorderless
                                                     backing:NSBackingStoreBuffered defer:NO];
    NSWindow *w = self.window;
    w.title = @"Gaze Bridge";
    w.releasedWhenClosed = NO;
    w.opaque = NO;
    w.backgroundColor = NSColor.clearColor;
    w.hasShadow = YES;
    w.movableByWindowBackground = YES;
    NSView *v = w.contentView;
    v.wantsLayer = YES;
    CAGradientLayer *bg = [CAGradientLayer layer];
    bg.frame = r;
    bg.cornerRadius = 26;
    bg.cornerCurve = kCACornerCurveContinuous;
    bg.masksToBounds = YES;
    bg.startPoint = CGPointMake(0, 1);
    bg.endPoint = CGPointMake(1, 0);
    bg.colors = @[(id)[NSColor colorWithSRGBRed:.22 green:.42 blue:.95 alpha:1].CGColor,
                  (id)[NSColor colorWithSRGBRed:.45 green:.34 blue:.93 alpha:1].CGColor,
                  (id)[NSColor colorWithSRGBRed:.62 green:.26 blue:.85 alpha:1].CGColor];
    [v.layer addSublayer:bg];

    /* rings travel outwards from the icon while it works, as in the disk's window */
    CGPoint eye = CGPointMake(88, 84);
    BOOL calm = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    for (int i = 0; i < 3; i++) {
        CAShapeLayer *wave = [CAShapeLayer layer];
        wave.frame = CGRectMake(eye.x - 52, eye.y - 52, 104, 104);
        CGPathRef p = CGPathCreateWithEllipseInRect(CGRectMake(0, 0, 104, 104), NULL);
        wave.path = p; CGPathRelease(p);
        wave.fillColor = nil;
        wave.strokeColor = NSColor.whiteColor.CGColor;
        wave.lineWidth = .8;
        wave.opacity = calm ? .16 - .04 * i : 0;
        if (calm) wave.transform = CATransform3DMakeScale(1.5 + .6 * i, 1.5 + .6 * i, 1);
        else {
            CABasicAnimation *grow = [CABasicAnimation animationWithKeyPath:@"transform.scale"];
            grow.fromValue = @1; grow.toValue = @3.4;
            CABasicAnimation *fade = [CABasicAnimation animationWithKeyPath:@"opacity"];
            fade.fromValue = @.4; fade.toValue = @0;
            CAAnimationGroup *g = [CAAnimationGroup animation];
            g.animations = @[grow, fade];
            g.duration = 4.2; g.repeatCount = HUGE_VALF; g.timeOffset = 1.4 * i;
            [wave addAnimation:g forKey:@"wave"];
        }
        [bg addSublayer:wave];
    }
    CAShapeLayer *track = [CAShapeLayer layer];
    self.ring = [CAShapeLayer layer];
    CGMutablePathRef circle = CGPathCreateMutable();
    CGPathAddArc(circle, NULL, eye.x, eye.y, 52, M_PI_2, M_PI_2 - 2 * M_PI, true);
    for (CAShapeLayer *l in @[track, self.ring]) {
        l.path = circle;
        l.fillColor = nil;
        l.lineWidth = 5;
        l.lineCap = kCALineCapRound;
        l.strokeColor = [NSColor colorWithWhite:1 alpha:l == track ? .22 : 1].CGColor;
        [v.layer addSublayer:l];
    }
    CGPathRelease(circle);
    self.ring.strokeEnd = 0;
    NSImageView *icon = [[NSImageView alloc] initWithFrame:NSMakeRect(eye.x - 36, eye.y - 36, 72, 72)];
    icon.image = [NSWorkspace.sharedWorkspace iconForFile:self.bundle];
    icon.imageScaling = NSImageScaleProportionallyUpOrDown;
    [v addSubview:icon];

    self.title = [self text:say(@"Installing Gaze Bridge", @"A instalar o Gaze Bridge") size:20
                     weight:NSFontWeightBold frame:NSMakeRect(168, 84, 256, 28)];
    self.note = [self text:say(@"Getting ready…", @"A preparar…") size:13.5
                    weight:NSFontWeightMedium frame:NSMakeRect(168, 44, 250, 38)];
    [w center];
    [w makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)failed:(NSString *)why {
    self.title.stringValue = say(@"Couldn’t install", @"Não foi possível instalar");
    self.note.stringValue = why;
    self.note.frame = NSMakeRect(168, 60, 250, 36);
    self.title.frame = NSMakeRect(168, 98, 256, 28);
    self.ring.hidden = YES;
    NSButton *b = [NSButton buttonWithTitle:say(@"Close", @"Fechar") target:NSApp action:@selector(terminate:)];
    b.bezelStyle = NSBezelStylePush;
    b.keyEquivalent = @"\r";
    [b sizeToFit];
    b.frameOrigin = NSMakePoint(163, 24);
    [self.window.contentView addSubview:b];
    self.close = b;
}

/* Ejects the disk once this app has quit. */
- (void)leave {
    char *args[] = { "/bin/sh", "-c",
        /* for a minute: after a first open, macOS may still be checking the app there */
        "i=0; while [ $i -lt 40 ] && [ -d \"$1/Gaze Bridge.app\" ]; do sleep 1.5; "
        "/usr/bin/hdiutil detach \"$1\" && exit; i=$((i+1)); done",
        "eject", (char *)self.disk.fileSystemRepresentation, NULL };
    pid_t pid;
    chdir("/");
    posix_spawn_file_actions_t quiet;
    posix_spawn_file_actions_init(&quiet);
    for (int fd = 0; fd < 3; fd++) posix_spawn_file_actions_addopen(&quiet, fd, "/dev/null", O_RDWR, 0);
    posix_spawn(&pid, args[0], &quiet, NULL, args, environ);
    [NSApp terminate:nil];
}

- (void)open:(NSString *)app {
    NSWorkspaceOpenConfiguration *how = [NSWorkspaceOpenConfiguration configuration];
    how.createsNewApplicationInstance = YES;
    how.allowsRunningApplicationSubstitution = NO;
    [NSWorkspace.sharedWorkspace openApplicationAtURL:[NSURL fileURLWithPath:app] configuration:how
        completionHandler:^(NSRunningApplication *running, NSError *err) {
        (void)running;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (err) { [self failed:say(@"It’s in Applications. Open it from there.",
                                        @"Está em Aplicações. Abra-o a partir daí.")]; return; }
            [self leave];
        });
    }];
}

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    (void)n;
    if (!self.disk) {
        [self show];
        self.ring.strokeEnd = 1;
        self.title.stringValue = say(@"Already running", @"Já está a funcionar");
        self.note.stringValue = say(@"Look for the eye in the menu bar.", @"Procure o olho na barra de menus.");
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2500 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
        return;
    }
    NSFileManager *fm = NSFileManager.defaultManager;
    /* people without an admin account get it in their own Applications folder */
    NSString *folder = [fm isWritableFileAtPath:@"/Applications"] ? @"/Applications"
                     : [NSHomeDirectory() stringByAppendingPathComponent:@"Applications"];
    NSString *target = [folder stringByAppendingPathComponent:APP];
    NSDictionary *(^info)(NSString *) = ^(NSString *app) {
        return [NSDictionary dictionaryWithContentsOfFile:[app stringByAppendingPathComponent:@"Contents/Info.plist"]];
    };
    NSString *mine = info(self.bundle)[@"CFBundleShortVersionString"] ?: @"";
    NSString *theirs = info(target)[@"CFBundleShortVersionString"];
    /* This very build is there already: don't install it again. (Hold Option to do it anyway.) */
    if (theirs && [theirs isEqual:mine] && [info(target)[@"CFBundleVersion"] isEqual:info(self.bundle)[@"CFBundleVersion"]] &&
        [fm isExecutableFileAtPath:[target stringByAppendingPathComponent:@"Contents/MacOS/Gaze Bridge"]] &&
        !(NSEvent.modifierFlags & NSEventModifierFlagOption)) {
        BOOL running = is_running(target);
        [self show];
        self.ring.strokeEnd = 1;
        self.title.stringValue = say(@"Already installed", @"Já está instalado");
        self.note.stringValue = running ? say(@"And running. Look for the eye in the menu bar.",
                                              @"E a funcionar. Procure o olho na barra de menus.")
                                        : say(@"Opening. Look for the eye in the menu bar.",
                                              @"A abrir. Procure o olho na barra de menus.");
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2500 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
            if (running) [self leave]; else [self open:target];
        });
        return;
    }
    if (theirs && [theirs compare:mine options:NSNumericSearch] == NSOrderedDescending) {
        NSAlert *a = [NSAlert new];
        a.messageText = [NSString stringWithFormat:say(@"You already have Gaze Bridge %@", @"Já tem o Gaze Bridge %@"), theirs];
        a.informativeText = [NSString stringWithFormat:say(@"This is the older version %@.", @"Esta é a versão %@, mais antiga."), mine];
        [a addButtonWithTitle:[NSString stringWithFormat:say(@"Keep %@", @"Manter a %@"), theirs]];
        [a addButtonWithTitle:[NSString stringWithFormat:say(@"Install %@", @"Instalar a %@"), mine]];
        [NSApp activateIgnoringOtherApps:YES];
        if ([a runModal] == NSAlertFirstButtonReturn) { [NSApp terminate:nil]; return; }
    }
    [self show];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        __block int shown = -1;
        NSString *why = install(self.bundle.fileSystemRepresentation, folder, ^(double part) {
            int pct = (int)(part * 100);
            if (pct == shown) return;
            shown = pct;
            dispatch_async(dispatch_get_main_queue(), ^{
                self.ring.strokeEnd = part;
                self.note.stringValue = [NSString stringWithFormat:@"%d%%", pct];
            });
        });
        dispatch_async(dispatch_get_main_queue(), ^{
            if (why) { [self failed:why]; return; }
            self.ring.strokeEnd = 1;
            self.title.stringValue = say(@"Installed", @"Instalado");
            self.note.stringValue = say(@"Opening. Look for the eye in the menu bar.",
                                        @"A abrir. Procure o olho na barra de menus.");
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 1500 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{
                [self open:target];
            });
        });
    });
}

@end

static void run(const char *bundle, NSString *disk) {
    static Installer *me;
    me = [Installer new];
    me.bundle = @(bundle);
    me.disk = disk;
    NSApplication *app = NSApplication.sharedApplication;
    /* No Dock icon: macOS counts the app we open as ours and would keep that icon, "running in
       the background", and a click on it would open this installer again. */
    app.activationPolicy = NSApplicationActivationPolicyAccessory;
    app.delegate = me;
    [app run];
}

int install_from_disk_image(const char *bundle) {
    @autoreleasepool {
        NSString *disk = disk_image(bundle);
        if (disk) run(bundle, disk);
        return disk != nil;
    }
}

int already_running(const char *bundle) {
    @autoreleasepool {
        /* it may be quitting right now, to start again with a new permission */
        for (int i = 0; is_running(@(bundle)); i++) {
            if (i == 8) { run(bundle, nil); return 1; }
            usleep(200000);
        }
        return 0;
    }
}
