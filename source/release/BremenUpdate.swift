import AppKit

// The launcher passes plain text only. A single, explicit response authorizes
// this version. Escape and the default action both keep the installed version.
func offer(_ current: String, _ next: String, _ notes: String, testButton: Int? = nil) -> Bool {
    let alert = NSAlert()
    let app = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent().appendingPathComponent("BREMEN.app")
    alert.icon = NSWorkspace.shared.icon(forFile: app.path)
    alert.messageText = "BREMEN \(next) 업데이트"
    let summary = notes.isEmpty ? "" : "\n\n" + notes
    alert.informativeText = "현재 버전  \(current)" + summary
        + "\n\n설치를 선택하면 새 버전을 내려받고 기존 작업을 백업합니다. ‘나중에’를 선택하면 현재 버전을 열고 다음 실행 때 다시 묻습니다."
    let later = alert.addButton(withTitle: "나중에")
    let install = alert.addButton(withTitle: "업데이트 설치")
    install.keyEquivalent = ""
    later.keyEquivalent = "\u{1b}"
    alert.window.defaultButtonCell = later.cell as? NSButtonCell
    if let index = testButton {
        precondition(alert.window.defaultButtonCell === later.cell && install.keyEquivalent.isEmpty)
        DispatchQueue.main.async { alert.buttons[index].performClick(nil) }
    }
    return alert.runModal() == .alertSecondButtonReturn
}

let args = CommandLine.arguments
let application = NSApplication.shared
application.setActivationPolicy(.accessory)
application.activate(ignoringOtherApps: true)
if args.count == 2 && args[1] == "--self-test" {
    precondition(!offer("1.0.0", "1.1.0", "시험용 변경 내용", testButton: 0))
    precondition(offer("1.0.0", "1.1.0", "시험용 변경 내용", testButton: 1))
    exit(0)
}
if args.count == 2 && args[1] == "failed" {
    let alert = NSAlert()
    alert.messageText = "업데이트를 설치하지 못했습니다"
    alert.informativeText = "현재 버전으로 엽니다. 인터넷 연결과 GitHub 접근 권한을 확인한 뒤 다시 시도해 주세요."
    alert.addButton(withTitle: "확인")
    alert.runModal()
    exit(0)
}
guard args.count == 5, args[1] == "offer" else { exit(1) }
exit(offer(args[2], args[3], args[4]) ? 10 : 0)
