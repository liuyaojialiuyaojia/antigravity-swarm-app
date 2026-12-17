import UIKit

/// Where a conversation runs: the machine and the folder. Every conversation's header names both;
/// a new one picks them in the composer's "+" menu (Machine, Folder), and the choice stays for the
/// next conversation until changed.
@MainActor
enum Place {
    /// A path with the home folder shown as `~`.
    static func tilde(_ path: String) -> String {
        path.replacingOccurrences(of: #"^/(?:Users|home)/[^/]+"#, with: "~", options: .regularExpression)
    }

    /// "pslab-a800 · ~/Research/X", or whichever half is known.
    static func label(machine: String?, cwd: String?) -> String? {
        let parts = [machine, cwd.map(tilde)].compactMap { $0?.isEmpty == false ? $0 : nil }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// A typed folder as the hub takes it: `~/…` or an absolute path; a bare name is under `~`.
    static func normalize(_ text: String) -> String? {
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return nil }
        if !t.hasPrefix("~") && !t.hasPrefix("/") { t = "~/" + t }
        while t.count > 1, t.hasSuffix("/") { t.removeLast() }
        return t
    }

    /// The Machine and Folder submenus of the new conversation's "+" menu.
    static func menu(_ model: AppModel, from view: UIView) -> [UIMenuElement] {
        let machine = UIMenu(title: "Machine", subtitle: model.newMachine ?? "Auto",
                             image: UIImage(systemName: "desktopcomputer"), children: [
            UIDeferredMenuElement.uncached { [weak model] done in
                guard let model else { return done([]) }
                Task { @MainActor in
                    await model.refreshMachines()
                    done(machineItems(model))
                }
            },
        ])
        let folder = UIMenu(title: "Folder", subtitle: folderSubtitle(model),
                            image: UIImage(systemName: "folder"), children: [
            UIDeferredMenuElement.uncached { [weak model, weak view] done in
                guard let model else { return done([]) }
                Task { @MainActor in
                    if let m = model.newMachine, model.machineMetas[m] == nil { await model.loadMachineMeta(m) }
                    done(folderItems(model, from: view))
                }
            },
        ])
        return [UIMenu(options: .displayInline, children: [machine, folder])]
    }

    private static func folderSubtitle(_ model: AppModel) -> String {
        if let cwd = model.newCwd {
            return model.newFolders.first(where: { $0.path == cwd })?.name ?? tilde(cwd)
        }
        return model.newFolders.first?.name ?? "Default"
    }

    private static func machineItems(_ model: AppModel) -> [UIMenuElement] {
        let auto = UIAction(title: "Auto", subtitle: model.machines.first(where: \.isDefault)?.name,
                            state: model.newMachine == nil ? .on : .off) { [weak model] _ in
            model?.newMachine = nil
        }
        var items: [UIMenuElement] = [auto]
        var list = model.machines
        // A chosen machine the hub no longer lists stays visible, so the checkmark has a row.
        if let chosen = model.newMachine, !list.contains(where: { $0.name == chosen }) {
            list.append(MachineInfo(name: chosen))
        }
        let rows: [UIMenuElement] = list.map { m in
            UIAction(title: m.online ? m.name : "\(m.name) (offline)",
                     state: model.newMachine == m.name ? .on : .off) { [weak model] _ in
                model?.newMachine = m.name
            }
        }
        if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }
        return items
    }

    private static func folderItems(_ model: AppModel, from view: UIView?) -> [UIMenuElement] {
        let folders = model.newFolders
        let current = model.newCwd ?? folders.first?.path
        let rows: [UIMenuElement] = folders.map { f in
            UIAction(title: f.name, subtitle: tilde(f.path), state: current == f.path ? .on : .off) { [weak model] _ in
                model?.newCwd = f.path
            }
        }
        var items = rows
        if folders.isEmpty {
            items.append(UIAction(title: "Default", state: model.newCwd == nil ? .on : .off) { [weak model] _ in
                model?.newCwd = nil
            })
        }
        let other = model.newCwd.flatMap { cwd in folders.contains(where: { $0.path == cwd }) ? nil : cwd }
        let ask = UIAction(title: "Other Folder…", subtitle: other.map(tilde), state: other == nil ? .off : .on) { [weak model, weak view] _ in
            guard let model else { return }
            askFolder(current: other ?? "~/", from: view) { text in
                if let path = normalize(text) { model.newCwd = path }
            }
        }
        items.append(UIMenu(options: .displayInline, children: [ask]))
        return items
    }

    private static func askFolder(current: String, from view: UIView?, done: @escaping (String) -> Void) {
#if targetEnvironment(macCatalyst)
        MacTextPrompt.show(title: "Folder", text: current, placeholder: "~/Research/…") { value in
            if let value { done(value) }
        }
#else
        guard var top = view?.window?.rootViewController else { return }
        while let next = top.presentedViewController { top = next }
        let alert = UIAlertController(title: "Folder", message: "A folder on the machine, such as ~/Research/paper.",
                                      preferredStyle: .alert)
        alert.addTextField { field in
            field.text = current
            field.placeholder = "~/Research/…"
            field.autocapitalizationType = .none
            field.autocorrectionType = .no
            field.clearButtonMode = .whileEditing
        }
        alert.addAction(UIAlertAction(title: "Cancel", style: .cancel))
        alert.addAction(UIAlertAction(title: "OK", style: .default) { [weak alert] _ in
            done(alert?.textFields?.first?.text ?? "")
        })
        top.present(alert, animated: true)
#endif
    }
}
