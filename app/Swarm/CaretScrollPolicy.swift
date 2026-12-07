import CoreGraphics

/// Decides when a scroll view's `contentOffset.y` observation should hide/debounce the native
/// text caret, and whether a cursor view should be masked.
///
/// On iOS touch drags, `isDragging` / `isDecelerating` are true, but on Mac Catalyst (and iPad
/// trackpad/mouse wheel or rubber-band bounce) both flags are often false while `contentOffset.y`
/// changes (app-bugs#256). Tracking the last triggered offset catches slow 0.5 pt/frame Retina
/// inertia steps while ignoring duplicate KVO fires (`oldY == newY`) and focus-scroll restores.
struct CaretScrollPolicy: Sendable {
    enum ScrollAction: Equatable, Sendable {
        case ignore
        case hideWhileScrolling
        case hideImmediately
    }

    /// Max legitimate height for a single-line composer caret; WebKit occasionally lays out a
    /// cursor view spanning an entire block (> composer height, app-bugs#199).
    static let maxValidCaretHeight: CGFloat = 60

    /// Minimum accumulated vertical scroll distance (pt) before treating a non-dragging KVO
    /// callback as real scroll motion.
    static let scrollDeltaThreshold: CGFloat = 0.5

    private var anchorY: CGFloat?

    mutating func reset(to y: CGFloat? = nil) {
        anchorY = y
    }

    mutating func handleContentOffsetChange(
        oldY: CGFloat?,
        newY: CGFloat,
        isDragging: Bool,
        isDecelerating: Bool,
        isRestoringFocusScroll: Bool,
        isEditingText: Bool
    ) -> ScrollAction {
        if isRestoringFocusScroll {
            anchorY = newY
            return .ignore
        }

        let userDragging = isDragging || isDecelerating
        let baseline = anchorY ?? oldY ?? newY
        let moved = abs(newY - baseline) > Self.scrollDeltaThreshold

        if userDragging || moved {
            anchorY = newY
            return isEditingText ? .hideWhileScrolling : .hideImmediately
        }

        if anchorY == nil {
            anchorY = baseline
        }
        return .ignore
    }

    static func shouldHideCaret(alpha: CGFloat, isEditingText: Bool, height: CGFloat) -> Bool {
        alpha == 0 || !isEditingText || height > maxValidCaretHeight
    }
}
