import AppKit
import WebKit

// This standalone host has no access to the BREMEN bridge or its credentials.
// A project runs only when the recipient opens the exported application.
final class Delivery: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    let root = Bundle.main.resourceURL!
    let queue = DispatchQueue(label: "local.application.requests")
    var window: NSWindow!
    var view: WKWebView!
    var page: URL { root.appendingPathComponent("project/index.html").standardizedFileURL }
    func applicationDidFinishLaunching(_ note: Notification) {
        let config = WKWebViewConfiguration()
        let controller = config.userContentController
        controller.addScriptMessageHandler(self, contentWorld: .page, name: "local")
        controller.addUserScript(WKUserScript(source: """
        window.bremenCall = async data => {
          const reply=await window.webkit.messageHandlers.local.postMessage({data});
          if(reply.error) throw new Error(reply.error);
          return reply.value;
        };
        window.bremenFolder = () => window.webkit.messageHandlers.local.postMessage({choose:true});
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        view=WKWebView(frame:.zero,configuration:config)
        view.navigationDelegate=self
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1120,height:760),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        window.title=Bundle.main.object(forInfoDictionaryKey:"CFBundleName") as? String ?? "Application"
        window.minSize=NSSize(width:720,height:520)
        window.contentView=view
        window.center()
        window.makeKeyAndOrderFront(nil)
        let menu=NSMenu()
        for (title,actions) in [("App",[("종료","terminate:","q")]),("편집",[("실행 취소","undo:","z"),("잘라내기","cut:","x"),("복사","copy:","c"),("붙여넣기","paste:","v"),("전체 선택","selectAll:","a")]),("윈도우",[("닫기","performClose:","w"),("최소화","performMiniaturize:","m")])] {
            let item=NSMenuItem();menu.addItem(item)
            let sub=NSMenu(title:title);item.submenu=sub
            for (label,action,key) in actions { sub.addItem(withTitle:label,action:Selector(action),keyEquivalent:key) }
        }
        NSApp.mainMenu=menu
        view.loadFileURL(page,allowingReadAccessTo:page.deletingLastPathComponent())
        NSApp.activate(ignoringOtherApps:true)
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ app:NSApplication)->Bool { true }
    func webView(_ webView:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        let url=action.request.url?.absoluteString.components(separatedBy:"#").first
        decisionHandler(url==page.absoluteString ? .allow : .cancel)
    }
    func userContentController(_ c:WKUserContentController,didReceive msg:WKScriptMessage,replyHandler reply:@escaping(Any?,String?)->Void) {
        guard msg.frameInfo.isMainFrame,view.url?.absoluteString.components(separatedBy:"#").first==page.absoluteString,
              let body=msg.body as? [String:Any] else {reply(nil,"허용되지 않은 화면입니다.");return}
        if body["choose"] as? Bool == true {
            let panel=NSOpenPanel();panel.canChooseDirectories=true;panel.canChooseFiles=false
            panel.beginSheetModal(for:window){response in reply(response == .OK ? panel.url?.path ?? "" : "",nil)}
            return
        }
        guard let data=body["data"],JSONSerialization.isValidJSONObject(data),
              let input=try? JSONSerialization.data(withJSONObject:data) else {reply(nil,"입력을 확인하세요.");return}
        queue.async {
            do {
                let result=try self.call(input)
                DispatchQueue.main.async {reply(result,nil)}
            } catch {
                DispatchQueue.main.async {reply(nil,error.localizedDescription)}
            }
        }
    }
    func call(_ input:Data) throws -> Any {
        let fm=FileManager.default
        let data=fm.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0].appendingPathComponent(Bundle.main.bundleIdentifier!)
        try fm.createDirectory(at:data,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
        let p=Process(),source=Pipe(),output=Pipe()
        p.executableURL=root.appendingPathComponent("runtime/bin/python3.13")
        p.arguments=["-I","-B",root.appendingPathComponent("worker.py").path]
        p.environment=["HOME":NSHomeDirectory(),"PATH":"/usr/bin:/bin","TMPDIR":NSTemporaryDirectory(),"LANG":"en_US.UTF-8"]
        p.currentDirectoryURL=data
        p.standardInput=source;p.standardOutput=output;p.standardError=FileHandle.nullDevice
        try p.run()
        try source.fileHandleForWriting.write(contentsOf:input)
        try source.fileHandleForWriting.close()
        let bytes=output.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return try JSONSerialization.jsonObject(with:bytes)
    }
}
let app=NSApplication.shared
let host=Delivery()
app.setActivationPolicy(.regular)
app.delegate=host
app.run()
