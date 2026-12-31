// Read the payload only from stdin. Never return pasteboard data.
#import <AppKit/AppKit.h>

static NSString *const concealed = @"org.nspasteboard.ConcealedType";

static NSInteger put(NSPasteboard *board, NSString *value, NSInteger expected) {
    if (!value.length || value.length > 2048 || board.changeCount != expected) return -1;
    [board prepareForNewContentsWithOptions:NSPasteboardContentsCurrentHostOnly];
    [board addTypes:@[concealed, NSPasteboardTypeString] owner:nil];
    if (![board setData:[NSData data] forType:concealed] ||
        ![board setString:value forType:NSPasteboardTypeString]) return -1;
    return board.changeCount;
}

static void expire(NSPasteboard *board, NSInteger stamp) {
    if (stamp >= 0 && board.changeCount == stamp) [board clearContents];
}

static int selfTest(void) {
    NSPasteboard *b = [NSPasteboard pasteboardWithUniqueName];
    NSInteger n = put(b, @"剪贴板测试", b.changeCount);
    BOOL valid = n >= 0 && [b.types containsObject:concealed] &&
        [[b stringForType:NSPasteboardTypeString] isEqualToString:@"剪贴板测试"];
    [b clearContents];
    [b setString:@"replacement" forType:NSPasteboardTypeString];
    expire(b, n);
    valid = valid && [[b stringForType:NSPasteboardTypeString] isEqualToString:@"replacement"] &&
        put(b, @"stale", n) < 0;
    expire(b, put(b, @"test", b.changeCount));
    valid = valid && ![b stringForType:NSPasteboardTypeString];
    [b releaseGlobally];
    return valid ? 0 : 1;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "self-test")) return selfTest();
        NSPasteboard *b = [NSPasteboard generalPasteboard];
        if (argc == 2 && !strcmp(argv[1], "stamp")) {
            printf("%ld\n", (long)b.changeCount);
            return 0;
        }
        if (argc != 3) return 2;
        char *end = NULL;
        long stamp = strtol(argv[2], &end, 10);
        if (end == argv[2] || *end || stamp < 0) return 2;
        if (!strcmp(argv[1], "expire")) {
            expire(b, stamp);
            return 0;
        }
        if (strcmp(argv[1], "put")) return 2;
        NSData *data = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        NSString *value = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
        NSInteger n = put(b, value, stamp);
        if (n < 0) return 1;
        printf("%ld\n", (long)n);
        return 0;
    }
}
