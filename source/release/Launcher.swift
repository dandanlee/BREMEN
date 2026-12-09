import AppKit
let root=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/BREMEN Distribution")
do {
    let v=try String(contentsOf:root.appendingPathComponent("current"),encoding:.utf8).trimmingCharacters(in:.whitespacesAndNewlines)
    guard v.range(of:#"^[0-9]+\.[0-9]+\.[0-9]+$"#,options:.regularExpression) != nil else {throw CocoaError(.fileReadCorruptFile)}
    let folder=root.appendingPathComponent("versions/"+v)
    #if arch(arm64)
    let arch="arm64"
    #else
    let arch="x86_64"
    #endif
    let p=Process()
    p.executableURL=folder.appendingPathComponent("runtime/"+arch+"/bin/python3.13")
    p.arguments=["-I","-B",folder.appendingPathComponent("install.py").path,"launch"]
    p.currentDirectoryURL=folder
    try p.run()
    p.waitUntilExit()
    if p.terminationStatus != 0 {throw CocoaError(.executableLoad)}
} catch {
    let alert=NSAlert()
    alert.messageText="BREMEN을 열지 못했습니다."
    alert.informativeText="이미 실행 중인지 확인하거나 설치 파일을 다시 열어 주세요. "+error.localizedDescription
    alert.runModal()
    exit(1)
}
