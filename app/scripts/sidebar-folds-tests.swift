// Unit tests for SidebarFolds, what folds in the chat list (app-bugs#212). Run by
// scripts/agent-state-check.js, which compiles this with Swarm/SidebarFolds.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

typealias F = SidebarFolds
let empty = F(raw: "")

// Section headers never fold, also when an old build left them folded.
let legacy = F(raw: "pinned\nrecent\nsection:Work\narchived\ngroup:c1")
check(legacy.isExpanded("pinned", searching: false), "Pinned stays open despite a stored fold")
check(legacy.isExpanded("recent", searching: false), "Recent stays open despite a stored fold")
check(legacy.isExpanded("section:Work", searching: false), "a section stays open despite a stored fold")
check(legacy.raw == "archived\ngroup:c1", "old section keys are dropped on the next write, got \(legacy.raw)")
check(legacy.toggling("pinned") == legacy, "Pinned cannot be toggled")
check(legacy.toggling("recent") == legacy, "Recent cannot be toggled")
check(!F.folds("group:"), "an empty group key does not fold")

// Groups start open and fold.
check(empty.isExpanded(F.group("c1"), searching: false), "a group starts open")
let folded = empty.toggling(F.group("c1"))
check(!folded.isExpanded(F.group("c1"), searching: false), "a toggled group is folded")
check(folded.isExpanded(F.group("c2"), searching: false), "folding one group leaves the others open")
check(folded.raw == "group:c1", "the fold is stored as group:<id>, got \(folded.raw)")
check(F(raw: folded.raw) == folded, "the stored folds read back the same")
check(folded.toggling(F.group("c1")) == empty, "toggling again opens it")
check(F(raw: "group:c1\ngroup:c1").raw == "group:c1", "duplicate keys collapse")

// Archived starts folded and opens.
check(!empty.isExpanded(F.archived, searching: false), "Archived starts folded")
check(empty.toggling(F.archived).isExpanded(F.archived, searching: false), "Archived opens when toggled")

// A search opens everything.
check(folded.isExpanded(F.group("c1"), searching: true), "a search opens a folded group")
check(empty.isExpanded(F.archived, searching: true), "a search opens Archived")

// Folded hides every worker, asking or not (app-bugs#235); open shows all, in order.
let workers = ["p1", "p2", "f1"]
check(F.shownWorkers(workers, expanded: true) == workers, "open shows every worker")
check(F.shownWorkers(workers, expanded: false).isEmpty, "folded hides every worker")

// A folded chat shows the worker that wants the user most in place of its chevron.
typealias A = F.Attention
check(F.collapsedIndicator([("p1", nil), ("p2", .unread), ("f1", .asking)], expanded: false) == "f1", "a question beats unread")
check(F.collapsedIndicator([("p1", .unread), ("p2", .unread)], expanded: false) == "p1", "the first among equals")
check(F.collapsedIndicator([("p1", .asking), ("f1", .asking)], expanded: false) == "p1", "the first of two questions")
check(F.collapsedIndicator([("p1", nil), ("p2", nil)], expanded: false) == nil, "nothing wanted: the chevron")
check(F.collapsedIndicator([("p1", .asking)], expanded: true) == nil, "open: always the chevron")
check(F.collapsedIndicator([], expanded: false) == nil, "no workers")
check(A.asking > A.unread, "asking outranks unread")

// The highlight falls back to the parent when the selected worker's row is hidden.
check(F.selectsParent("c1", selection: "c1", ownerOfSelection: nil, shownWorkers: workers), "the parent itself")
check(!F.selectsParent("c1", selection: "p1", ownerOfSelection: "c1", shownWorkers: workers), "a shown worker lights its own row")
check(F.selectsParent("c1", selection: "p1", ownerOfSelection: "c1", shownWorkers: ["f1"]), "a folded-away worker lights the parent")
check(F.selectsParent("c1", selection: "w9", ownerOfSelection: "c1", shownWorkers: workers), "an unlisted worker lights the parent")
check(!F.selectsParent("c1", selection: "w9", ownerOfSelection: "c2", shownWorkers: []), "another group's worker does not")
check(!F.selectsParent("c1", selection: nil, ownerOfSelection: nil, shownWorkers: []), "nothing selected")

if failures > 0 { print("sidebar folds tests: \(failures) FAILED"); exit(1) }
print("sidebar folds tests: PASSED")
