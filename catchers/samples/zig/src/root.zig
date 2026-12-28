const std = @import("std");

test "adds an item" {
    try std.testing.expect(true);
}
test "totals with tax" {
    try std.testing.expectEqual(1, 2);
}
test "empties" {
    try std.testing.expect(false);
}
test "is for later" {
    return error.SkipZigTest;
}
