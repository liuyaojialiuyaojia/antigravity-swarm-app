import CoreGraphics
import Foundation

var failed = 0
@MainActor
func check(_ cond: Bool, _ msg: String) {
    if !cond {
        fputs("FAIL: \(msg)\n", stderr)
        failed += 1
    }
}

// 1. Duplicate KVO notifications (oldY == newY) and sub-threshold jitter do not hide the caret.
do {
    var policy = CaretScrollPolicy()
    check(
        policy.handleContentOffsetChange(
            oldY: 0, newY: 0,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .ignore,
        "zero-delta KVO fire must be ignored"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 0, newY: 0.25,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .ignore,
        "tiny 0.25 pt jitter must be ignored"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 0.25, newY: 0,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .ignore,
        "returning from 0.25 pt jitter back to baseline must be ignored"
    )
}

// 2. Mac Catalyst trackpad/mouse wheel scroll & rubber-band bounce (app-bugs#256):
//    isDragging and isDecelerating are both false, yet contentOffset.y changes every frame.
do {
    var policy = CaretScrollPolicy()
    let trace: [CGFloat] = [4689, 4691, 4695, 4701, 4718, 4728, 4750, 4748, 4747, 4745, 4727, 4725, 4689]
    var prev = trace[0]
    for y in trace.dropFirst() {
        let act = policy.handleContentOffsetChange(
            oldY: prev, newY: y,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        )
        check(act == .hideWhileScrolling, "wheel/bounce \(prev) -> \(y) while editing must hideWhileScrolling, got \(act)")
        prev = y
    }
}

// 3. Non-editing scroll immediately hides any stray caret even without touch dragging.
do {
    var policy = CaretScrollPolicy()
    let act = policy.handleContentOffsetChange(
        oldY: 100, newY: 120,
        isDragging: false, isDecelerating: false,
        isRestoringFocusScroll: false, isEditingText: false
    )
    check(act == .hideImmediately, "wheel scroll when not editing must hideImmediately, got \(act)")
}

// 4. Slow 2x Retina 0.5 pt/frame trackpad inertia accumulates past 0.5 pt and still renews debounce.
do {
    var policy = CaretScrollPolicy()
    check(
        policy.handleContentOffsetChange(
            oldY: 100.0, newY: 100.5,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .ignore,
        "single 0.5 pt step is at threshold"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 100.5, newY: 101.0,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .hideWhileScrolling,
        "second 0.5 pt step accumulates 1.0 pt > 0.5 and must trigger hideWhileScrolling"
    )
}

// 5. Focus-scroll restoration is ignored and re-anchors baseline so normal scrolling resumes cleanly.
do {
    var policy = CaretScrollPolicy()
    _ = policy.handleContentOffsetChange(
        oldY: 2000, newY: 2000,
        isDragging: false, isDecelerating: false,
        isRestoringFocusScroll: false, isEditingText: true
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 1500, newY: 2000,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: true, isEditingText: true
        ) == .ignore,
        "focus-scroll restoration must never hide caret"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 2000, newY: 2000.2,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .ignore,
        "sub-threshold noise after restore stays ignored"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 2000.2, newY: 1998,
            isDragging: false, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .hideWhileScrolling,
        "real wheel scroll after restore must hide caret"
    )
}

// 6. iOS touch dragging / decelerating always hides caret even on 0-delta callbacks.
do {
    var policy = CaretScrollPolicy()
    check(
        policy.handleContentOffsetChange(
            oldY: 500, newY: 500,
            isDragging: true, isDecelerating: false,
            isRestoringFocusScroll: false, isEditingText: true
        ) == .hideWhileScrolling,
        "touch drag while editing must hideWhileScrolling"
    )
    check(
        policy.handleContentOffsetChange(
            oldY: 500, newY: 500,
            isDragging: false, isDecelerating: true,
            isRestoringFocusScroll: false, isEditingText: false
        ) == .hideImmediately,
        "decelerating while not editing must hideImmediately"
    )
}

// 7. Caret masking rules (including app-bugs#199 giant caret protection).
check(!CaretScrollPolicy.shouldHideCaret(alpha: 1, isEditingText: true, height: 22), "normal editing caret must show")
check(CaretScrollPolicy.shouldHideCaret(alpha: 0, isEditingText: true, height: 22), "alpha 0 must hide")
check(CaretScrollPolicy.shouldHideCaret(alpha: 1, isEditingText: false, height: 22), "non-editing caret must hide")
check(CaretScrollPolicy.shouldHideCaret(alpha: 1, isEditingText: true, height: 61), "giant caret > 60 pt must hide")
check(!CaretScrollPolicy.shouldHideCaret(alpha: 1, isEditingText: true, height: 60), "60 pt caret is within maxValidCaretHeight")

if failed > 0 {
    fputs("caret scroll tests: \(failed) FAILED\n", stderr)
    exit(1)
}
print("caret scroll tests: PASSED")
