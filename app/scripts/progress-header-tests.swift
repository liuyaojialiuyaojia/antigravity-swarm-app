// Unit tests for WorkProgress group header visibility in the Overview (app-bugs#248).
// Run by scripts/agent-state-check.js, which compiles this with Swarm/Models.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

func step(_ id: String, status: String = "working") -> WorkProgress.Step {
    WorkProgress.Step(id: id, title: "Step \(id)", status: status)
}

let empty = WorkProgress(updated: nil, groups: [])
check(empty.isEmpty, "no groups is empty")
check(empty.nonEmptyGroups.isEmpty, "no groups has 0 non-empty groups")
check(!empty.showsGroupHeaders, "no groups hides headers")

let singleEmpty = WorkProgress(updated: nil, groups: [
    WorkProgress.Group(title: "Empty", steps: []),
])
check(singleEmpty.isEmpty, "single empty group is empty")
check(!singleEmpty.showsGroupHeaders, "single empty group hides headers")

let single = WorkProgress(updated: nil, groups: [
    WorkProgress.Group(title: "Agentix 进展", steps: [step("1")]),
])
check(!single.isEmpty, "single non-empty group is not empty")
check(single.nonEmptyGroups.count == 1, "single non-empty group count is 1")
check(!single.showsGroupHeaders, "single non-empty group hides header")

let singlePlusEmpty = WorkProgress(updated: nil, groups: [
    WorkProgress.Group(title: "Agentix 进展", steps: [step("1"), step("2", status: "completed")]),
    WorkProgress.Group(title: "Empty", steps: []),
])
check(singlePlusEmpty.nonEmptyGroups.count == 1, "empty trailing group is filtered out")
check(!singlePlusEmpty.showsGroupHeaders, "one non-empty + one empty group still hides header")

let multi = WorkProgress(updated: nil, groups: [
    WorkProgress.Group(title: "Phase 1", steps: [step("1", status: "completed")]),
    WorkProgress.Group(title: "Phase 2", steps: [step("2", status: "working")]),
])
check(multi.nonEmptyGroups.count == 2, "two non-empty groups count is 2")
check(multi.showsGroupHeaders, "two non-empty groups show headers")

let multiWithEmpty = WorkProgress(updated: nil, groups: [
    WorkProgress.Group(title: "Phase 1", steps: [step("1", status: "completed")]),
    WorkProgress.Group(title: "Blank", steps: []),
    WorkProgress.Group(title: "Phase 2", steps: [step("2", status: "pending")]),
])
check(multiWithEmpty.nonEmptyGroups.count == 2, "empty middle group is excluded")
check(multiWithEmpty.showsGroupHeaders, "two non-empty groups with an empty group still show headers")

if failures > 0 { print("progress header tests: \(failures) FAILED"); exit(1) }
print("progress header tests: PASSED")
