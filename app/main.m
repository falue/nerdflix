// Nerdflix in the menu bar: starts and stops the server with start.command and stop.command
// and shows its state. compile.sh makes the program from it; install.sh puts Nerdflix.app for
// this folder together, build.sh the one to download, which holds everything (nerdflix.sh).
#import <AppKit/AppKit.h>
#import <ServiceManagement/ServiceManagement.h>

static NSString *const kAddress = @"http://localhost:6373";
static const NSTimeInterval kPollSeconds = 3;

typedef NS_ENUM(NSInteger, State) { StateOff, StateStarting, StateReading, StateOn, StateStopping, StateUpdating };

@interface Nerdflix : NSObject <NSApplicationDelegate, NSMenuDelegate>
@property (nonatomic) State state;
@end

@implementation Nerdflix {
    NSStatusItem *_item;
    NSMenuItem *_status, *_update, *_newer, *_power, *_login;
    NSTask *_script;                // start.command or stop.command while it runs
    NSMutableArray *_whenFinished;  // blocks waiting for that script
    BOOL _openWhenReady, _updating;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    _whenFinished = [NSMutableArray new];
    NSImage *icon = [NSBundle.mainBundle imageForResource:@"menubar"];
    icon.size = NSMakeSize(18, 18);
    icon.template = YES;
    _item = [NSStatusBar.systemStatusBar statusItemWithLength:NSSquareStatusItemLength];
    _item.button.image = icon;
    _item.button.accessibilityLabel = @"Nerdflix";

    NSMenu *menu = [NSMenu new];
    menu.autoenablesItems = NO;
    menu.delegate = self;
    NSMenuItem *(^add)(NSString *, SEL, NSString *) = ^(NSString *title, SEL action, NSString *key) {
        NSMenuItem *entry = [menu addItemWithTitle:title action:action keyEquivalent:key];
        entry.target = self;
        return entry;
    };
    _status = add(@"", nil, @"");
    _status.enabled = NO;
    [menu addItem:NSMenuItem.separatorItem];
    add(@"Open Nerdflix", @selector(openBrowser), @"o");
    _update = add(@"Update Library", @selector(updateLibrary), @"u");
    _newer = add(@"", @selector(updateNerdflix), @"");
    _newer.hidden = YES;
    [menu addItem:NSMenuItem.separatorItem];
    _power = add(@"", @selector(startOrStop), @"");
    _login = add(@"Start at Login", @selector(toggleLogin), @"");
    [menu addItem:NSMenuItem.separatorItem];
    add(@"Quit", @selector(quit), @"q");
    _item.menu = menu;
    self.state = StateOff;

    // Opened by hand: also show it in the browser. At login only the server starts.
    NSAppleEventDescriptor *event = NSAppleEventManager.sharedAppleEventManager.currentAppleEvent;
    _openWhenReady = [event paramDescriptorForKeyword:keyAEPropData].enumCodeValue != keyAELaunchedAsLogInItem;
    [self pollThen:^{ if (self.state == StateOff) [self start]; }];
    NSTimer *timer = [NSTimer timerWithTimeInterval:kPollSeconds repeats:YES block:^(NSTimer *t) { [self pollThen:nil]; }];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSRunLoopCommonModes];  // also while the menu is open
}

// Double-clicked again while it runs
- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)visible {
    [self openBrowser];
    return NO;
}

// Also when logging out or shutting down
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    if (self.state == StateOff) return NSTerminateNow;
    [self stopThen:^{ [NSApp replyToApplicationShouldTerminate:YES]; }];
    return NSTerminateLater;
}

- (void)menuWillOpen:(NSMenu *)menu {
    _login.state = SMAppService.mainAppService.status == SMAppServiceStatusEnabled;
}

- (void)setState:(State)state {
    _state = state;
    _status.title = @[@"Nerdflix is off", @"Starting…", @"Reading the library…", @"Nerdflix is running", @"Stopping…", @"Updating…"][state];
    _power.title = state == StateOff || state == StateStarting ? @"Start" : @"Stop";
    _power.enabled = state != StateStarting && state != StateStopping && state != StateUpdating;
    _update.enabled = _newer.enabled = state == StateOn;
    _item.button.appearsDisabled = state != StateOn;
}

#pragma mark Server

// `answer`: the JSON object, also of an error; nil without one
- (void)request:(NSString *)path method:(NSString *)method timeout:(NSTimeInterval)timeout then:(void (^)(BOOL ok, NSDictionary *answer))done {
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:[NSURL URLWithString:[kAddress stringByAppendingString:path]]
                                                           cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:timeout];
    request.HTTPMethod = method;
    [[NSURLSession.sharedSession dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        BOOL ok = !error && ((NSHTTPURLResponse *)response).statusCode == 200;
        id answer = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        dispatch_async(dispatch_get_main_queue(), ^{ done(ok, [answer isKindOfClass:NSDictionary.class] ? answer : nil); });
    }] resume];
}

// Asks the server how it is; also notices when it was started or stopped elsewhere
- (void)pollThen:(void (^)(void))done {
    if (_script || _updating) return;
    [self request:@"/api/build-status" method:@"GET" timeout:5 then:^(BOOL ok, NSDictionary *answer) {
        if (self->_script || self->_updating) return;
        NSNumber *newer = answer[@"newer"];  // NSNull without a newer release
        self->_newer.hidden = ![newer isKindOfClass:NSNumber.class];
        self->_newer.title = [NSString stringWithFormat:@"Update to v%@", newer];
        self.state = !ok ? StateOff : [answer[@"ready"] boolValue] ? StateOn : StateReading;
        if (self.state != StateOff && self->_openWhenReady) [self openBrowser];
        if (done) done();
    }];
}

- (void)run:(NSArray<NSString *> *)command then:(void (^)(BOOL worked, NSString *output))done {
    NSString *folder = [NSBundle.mainBundle objectForInfoDictionaryKey:@"NerdflixFolder"];  // nil in the downloaded app
    NSString *log = [NSTemporaryDirectory() stringByAppendingPathComponent:[@"nerdflix-" stringByAppendingString:command[0]]];
    [NSFileManager.defaultManager createFileAtPath:log contents:nil attributes:nil];
    NSTask *script = [NSTask new];
    script.executableURL = [NSURL fileURLWithPath:@"/bin/bash"];
    script.arguments = folder ? command : [@[[NSBundle.mainBundle pathForResource:@"nerdflix" ofType:@"sh"]] arrayByAddingObjectsFromArray:command];
    script.currentDirectoryURL = [NSURL fileURLWithPath:folder ?: NSHomeDirectory()];
    script.standardInput = NSFileHandle.fileHandleWithNullDevice;
    script.standardOutput = [NSFileHandle fileHandleForWritingAtPath:log];  // not a pipe: the server outlives the script
    script.standardError = script.standardOutput;
    void (^finished)(BOOL) = ^(BOOL worked) {
        self->_script = nil;
        done(worked, [NSString stringWithContentsOfFile:log encoding:NSUTF8StringEncoding error:nil] ?: @"");
        NSArray *waiting = [self->_whenFinished copy];
        [self->_whenFinished removeAllObjects];
        for (void (^block)(void) in waiting) block();
    };
    script.terminationHandler = ^(NSTask *task) {
        dispatch_async(dispatch_get_main_queue(), ^{ finished(task.terminationStatus == 0); });
    };
    _script = script;
    NSError *error;
    if (![script launchAndReturnError:&error]) finished(NO);
}

- (void)start {
    if (_script) return;
    self.state = StateStarting;
    [self run:@[@"start.command", @"--no-browser"] then:^(BOOL worked, NSString *output) {
        self.state = worked ? StateReading : StateOff;
        if (worked) return [self pollThen:nil];
        self->_openWhenReady = NO;
        NSPredicate *problems = [NSPredicate predicateWithFormat:@"SELF BEGINSWITH '❌'"];
        NSArray *lines = [[output componentsSeparatedByString:@"\n"] filteredArrayUsingPredicate:problems];
        [self alert:@"Nerdflix did not start" text:lines.count ? [lines componentsJoinedByString:@"\n"] : output.length ? output : @"Has its folder been moved? Then run app/install.sh again."];
    }];
}

- (void)stopThen:(void (^)(void))done {
    _openWhenReady = NO;
    if (_script) {  // still starting (or stopping): afterwards
        __weak Nerdflix *app = self;
        [_whenFinished addObject:^{
            if (app.state != StateOff) return [app stopThen:done];
            if (done) done();
        }];
        return;
    }
    self.state = StateStopping;
    [self run:@[@"stop.command"] then:^(BOOL worked, NSString *output) {
        self.state = StateOff;
        if (done) done();
    }];
}

#pragma mark Menu

// In every state: the page itself shows when the library is still being read
- (void)openBrowser {
    _openWhenReady = self.state == StateOff || self.state == StateStarting;
    if (self.state == StateOff) return [self start];
    if (self.state == StateStopping) {  // starts again afterwards
        __weak Nerdflix *app = self;
        [_whenFinished addObject:^{ [app openBrowser]; }];
    } else if (self.state != StateStarting) [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:kAddress]];
}

- (void)updateLibrary {
    [self request:@"/api/library/update" method:@"POST" timeout:5 then:^(BOOL ok, NSDictionary *answer) {
        if (!ok) [self alert:@"The library could not be updated" text:@"Nerdflix does not answer. Stop and start it once."];
    }];
}

// Afterwards the server restarts by itself
- (void)updateNerdflix {
    _updating = YES;
    self.state = StateUpdating;
    [self request:@"/api/update" method:@"POST" timeout:600 then:^(BOOL ok, NSDictionary *answer) {
        self->_updating = NO;
        [self pollThen:nil];
        if (!ok) [self alert:@"Nerdflix could not be updated" text:answer[@"error"] ?: @"Nerdflix does not answer. Stop and start it once."];
    }];
}

- (void)startOrStop {
    if (self.state == StateOff) [self start];
    else [self stopThen:nil];
}

- (void)toggleLogin {
    SMAppService *service = SMAppService.mainAppService;
    NSError *error;
    BOOL worked = service.status == SMAppServiceStatusEnabled ? [service unregisterAndReturnError:&error] : [service registerAndReturnError:&error];
    if (service.status == SMAppServiceStatusRequiresApproval) [SMAppService openSystemSettingsLoginItems];
    else if (!worked) [self alert:@"macOS did not allow this" text:error.localizedDescription];
}

- (void)quit {
    if (self.state == StateOff) return [NSApp terminate:nil];
    [self stopThen:^{ [NSApp terminate:nil]; }];
}

- (void)alert:(NSString *)title text:(NSString *)text {
    NSAlert *alert = [NSAlert new];
    alert.messageText = title;
    alert.informativeText = text;
    [NSApp activateIgnoringOtherApps:YES];
    [alert runModal];
}

@end

int main(void) {
    @autoreleasepool {
        static Nerdflix *nerdflix;  // NSApp does not keep its delegate
        nerdflix = [Nerdflix new];
        NSApplication.sharedApplication.delegate = nerdflix;
        [NSApp run];
    }
}
