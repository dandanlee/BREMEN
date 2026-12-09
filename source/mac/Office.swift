import AppKit
import WebKit
import PDFKit
import UniformTypeIdentifiers

final class OfficeApp: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, NSWindowDelegate, NSMenuDelegate {
    private var window: NSWindow!
    private let appName = Bundle.main.object(forInfoDictionaryKey: "BremenDevelopment") as? Bool == true ? "BREMEN_DEV" : "BREMEN"
    private var view: WKWebView!
    private var statusItem: NSStatusItem?
    private let menuActivity = NSMenuItem(title: "업무 현황 확인 중", action: nil, keyEquivalent: "")
    private var worker: Process?
    private let input = Pipe()
    private let output = Pipe()
    private let writeQueue = DispatchQueue(label: "office.worker.input")
    private let readQueue = DispatchQueue(label: "office.worker.output")
    private let resourceQueue = DispatchQueue(label: "office.host.resources", qos: .utility)
    private let gpuQueue = DispatchQueue(label: "office.host.gpu", qos: .utility)
    private let hostResources = HostResourceSampler()
    private var closing = false
    private var backendIssue: String?
    private var pendingSourceOpens = Set<String>()
    private var pendingLogins = Set<String>()
    private var artifactActions = [String:String]()
    private var maintenanceRequest: String?
    private var captureJob = ""
    private var captures: [String:ScreenCapture] = [:]
    private var prototypeRequests: [String:(String,[String:Any])] = [:]
    private var artifactPreview: ArtifactPreview?
    private var resource: URL { Bundle.main.resourceURL! }

    func applicationDidFinishLaunching(_ notice: Notification) {
        NSApp.applicationIconImage = NSImage(contentsOf: resource.appendingPathComponent("Bremen.icns"))
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "office")
        if let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
            let script = "document.getElementById('appVersion').textContent = 'v\(version)'"
            config.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        }
        config.websiteDataStore = .nonPersistent()
        view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1350, height: 865),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.minSize = NSSize(width: 900, height: 620)
        window.title = appName == "BREMEN_DEV" ? appName : Bundle.main.object(forInfoDictionaryKey: "BremenPreviewStore") == nil ? "BREMEN" : "BREMEN · 개발판 " + (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")
        window.isReleasedWhenClosed = false
        window.setFrameAutosaveName(appName == "BREMEN_DEV" ? "BremenDevMain" : "OrchestratorOfficeMain")
        window.delegate = self
        window.contentView = view
        window.center()
        buildMenu()
        installStatusItem()
        startWorker()
        let ui = resource.appendingPathComponent("ui", isDirectory: true)
        view.loadFileURL(ui.appendingPathComponent("index.html"), allowingReadAccessTo: ui)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func buildMenu() {
        let menu = NSMenu()
        let appItem = NSMenuItem()
        menu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: appName + " 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let edit = NSMenuItem()
        menu.addItem(edit)
        let editMenu = NSMenu(title: "편집")
        for (name, selector, key) in [("실행 취소", "undo:", "z"), ("잘라내기", "cut:", "x"), ("복사", "copy:", "c"), ("붙여넣기", "paste:", "v"), ("모두 선택", "selectAll:", "a")] {
            editMenu.addItem(withTitle: name, action: NSSelectorFromString(selector), keyEquivalent: key)
        }
        edit.submenu = editMenu
        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: "윈도우")
        windowMenu.addItem(withTitle: "창 닫기", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = windowMenu
        menu.addItem(windowItem)
        NSApp.mainMenu = menu
    }

    private func installStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let image = NSImage(contentsOf: resource.appendingPathComponent("BremenMenu.png"))
        image?.size = NSSize(width: 20, height: 20)
        image?.isTemplate = true
        item.button?.image = image
        item.button?.toolTip = appName + " · 업무 공간"
        item.button?.setAccessibilityLabel(appName)
        let menu = NSMenu()
        menu.delegate = self
        menu.addItem(menuActivity)
        menu.addItem(.separator())
        menu.addItem(withTitle: appName + " 열기", action: #selector(showWorkspace), keyEquivalent: "").target = self
        menu.addItem(withTitle: "업무 관제 열기", action: #selector(showBoard), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: appName + " 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        item.menu = menu
        statusItem = item
    }

    func menuWillOpen(_ menu: NSMenu) {
        view.evaluateJavaScript("if (typeof sync === 'function') void sync(true)", completionHandler: nil)
    }

    @objc private func showBoard() {
        showWorkspace()
        view.evaluateJavaScript("if (typeof goto === 'function') goto('jobs')", completionHandler: nil)
    }

    @objc private func showWorkspace() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func startWorker() {
        #if arch(arm64)
        let arch = "arm64"
        #else
        let arch = "x86_64"
        #endif
        let managed = Bundle.main.object(forInfoDictionaryKey: "BremenDistribution") as? Bool == true
        let runtime = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("runtime/\(arch)/bin/python3.13")
        let paths = managed ? [runtime.path] : ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        guard let python = paths.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            backendIssue = "Python 3.9 이상이 필요합니다."
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.currentDirectoryURL = resource
        p.arguments = ["-B", "-u", "-m", "office.desktop"]
        p.standardInput = input
        p.standardOutput = output
        let log = Pipe()
        p.standardError = log
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = NSHomeDirectory() + "/.local/bin:/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        // A preview opened directly in Finder must use the same isolated store
        // as its launcher. Only the separately signed test copy accepts a test path.
        if let name = Bundle.main.object(forInfoDictionaryKey: "BremenPreviewStore") as? String {
            let testing = Bundle.main.object(forInfoDictionaryKey: "BremenTestCopy") as? Bool == true
            if !testing || (env["ORCHESTRATOR_DATA_DIR"] ?? "").isEmpty {
                let build = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
                let base = appName != "BREMEN_DEV" && build.lastPathComponent == "build"
                    ? build.deletingLastPathComponent().appendingPathComponent("private")
                    : FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/BremenPreviews")
                env["ORCHESTRATOR_DATA_DIR"] = base.appendingPathComponent(name).path
            }
        }
        env["PYTHONUTF8"] = "1"
        env.removeValue(forKey: "PYTHONPATH")
        env.removeValue(forKey: "PYTHONHOME")
        env["PYTHONNOUSERSITE"] = "1"
        if managed {
            env.removeValue(forKey: "ORCHESTRATOR_DATA_DIR")
            if env["SSL_CERT_FILE"] == nil { env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem" }
        }
        p.environment = env
        log.fileHandleForReading.readabilityHandler = { h in
            let bytes = h.availableData
            if bytes.isEmpty { h.readabilityHandler = nil }
            else { try? FileHandle.standardError.write(contentsOf: bytes) }
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, !self.closing else { return }
                self.backendIssue = "업무 엔진이 종료되었습니다. 열려 있는 다른 사무실을 확인한 뒤 앱을 다시 열어 주세요."
                self.menuActivity.title = "업무 엔진 연결 끊김"
                self.view.evaluateJavaScript("window.officeDisconnected && window.officeDisconnected()", completionHandler: nil)
            }
        }
        do {
            try p.run()
            worker = p
            readQueue.async { [weak self] in self?.readWorker() }
        } catch {
            backendIssue = "업무 엔진을 시작할 수 없습니다. " + error.localizedDescription
        }
    }

    private func readWorker() {
        var pending = Data()
        while true {
            let block = output.fileHandleForReading.availableData
            if block.isEmpty { break }
            pending.append(block)
            while let end = pending.firstIndex(of: 10) {
                let line = pending.subdata(in: pending.startIndex..<end)
                pending.removeSubrange(pending.startIndex...end)
                guard let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else { continue }
                DispatchQueue.main.async { [weak self] in self?.reply(object) }
            }
        }
    }

    private func reply(_ object: [String: Any]) {
        guard !closing else { return }
        if let value = object["value"] as? [String: Any], let workers = value["active"] as? [[String: Any]],
           let jobs = value["jobs"] as? [[String: Any]] {
            let approvals = jobs.reduce(0) { $0 + ($1["approvals"] as? Int ?? 0) }
            let activity = "작업 중 \(workers.count)명 · 승인 대기 \(approvals)건"
            menuActivity.title = activity
            statusItem?.button?.toolTip = "BREMEN · " + activity
        }
        if let key=object["id"] as? String,let (id,params)=prototypeRequests.removeValue(forKey:key) {
            guard let result=object["value"] as? [String:Any],let html=result["html"] as? String else {
                reply(["id":id,"error":object["error"] ?? "기준 시안을 열지 못했습니다."]); return
            }
            openCapture(id,params,html:html)
            return
        }
        var message = object
        if let id = object["id"] as? String, id == maintenanceRequest {
            maintenanceRequest = nil
            if object["error"] == nil {
                artifactPreview?.close()
                artifactPreview = nil
            }
        }
        if let id = object["id"] as? String, let action = artifactActions.removeValue(forKey:id), object["error"] == nil {
            guard let item = object["value"] as? [String:Any], let name = item["name"] as? String,
                  name == (name as NSString).lastPathComponent, let kind = item["kind"] as? String,
                  let encoded = item["data"] as? String, let bytes = Data(base64Encoded:encoded) else {
                reply(["id":id,"error":"저장된 아티팩트를 읽을 수 없습니다."]); return
            }
            if action == "saveOneArtifact" {
                ArtifactPreview.save(name:name,data:bytes,in:window) { result in
                    switch result {
                    case .success(let saved): self.reply(["id":id,"value":saved])
                    case .failure(let error): self.reply(["id":id,"error":error.localizedDescription])
                    }
                }
                return
            }
            do {
                let next = try ArtifactPreview(name:name,kind:kind,data:bytes,previewHTML:item["previewHTML"] as? String)
                artifactPreview?.close()
                artifactPreview = next
                next.show()
                message = ["id":id,"value":true]
            } catch { message = ["id":id,"error":error.localizedDescription] }
        }
        if let id = object["id"] as? String, pendingLogins.remove(id) != nil, object["error"] == nil {
            if object["value"] as? Bool == true {
                message = ["id":id,"value":true]
            } else if let path = object["value"] as? String, (path.hasSuffix("-login.command") || path.hasSuffix("-logout.command") || path.hasSuffix("-console.command")),
               NSWorkspace.shared.open(URL(fileURLWithPath: path)) {
                message = ["id":id,"value":true]
            } else { message = ["id":id,"error":"터미널을 열지 못했습니다."] }
        }
        if let id = object["id"] as? String, pendingSourceOpens.remove(id) != nil, object["error"] == nil {
            if let address = object["value"] as? String, let url = URL(string: address),
               ["https","http"].contains(url.scheme?.lowercased() ?? ""), url.host != nil,
               url.user == nil, url.password == nil, NSWorkspace.shared.open(url) {
                message = ["id": id, "value": true]
            } else {
                message = ["id": id, "error": "기본 브라우저에서 출처를 열 수 없습니다."]
            }
        }
        view.callAsyncJavaScript("window.officeReply(message)", arguments: ["message": message],
                                 in: nil, in: .page, completionHandler: nil)
    }

    private func forward(_ id: String, _ method: String, _ params: [String: Any]) {
        if let problem = backendIssue {
            reply(["id": id, "error": problem])
            return
        }
        guard var data = try? JSONSerialization.data(withJSONObject: ["id": id, "method": method, "params": params]) else {
            reply(["id": id, "error": "요청을 인코딩할 수 없습니다."])
            return
        }
        data.append(10)
        let bytes = data
        writeQueue.async { [weak self] in
            do { try self?.input.fileHandleForWriting.write(contentsOf: bytes) }
            catch { DispatchQueue.main.async { self?.reply(["id": id, "error": "업무 엔진 연결이 끊겼습니다."]) } }
        }
    }

    private func openCapture(_ id:String,_ p:[String:Any],html:String?) {
        guard let job=p["id"] as? String,let kind=p["kind"] as? String,
              (kind=="prototype" && html != nil) || kind=="actual" else {
            reply(["id":id,"error":"업무와 장면을 다시 선택하세요."]); return
        }
        let origin=ScreenCapture.localOrigin(p["origin"] as? String ?? "")
        guard kind=="prototype" || origin != nil else {
            reply(["id":id,"error":"이 Mac에서 실행한 데모의 기본 주소를 입력하세요. 예) http://127.0.0.1:8000"]); return
        }
        if job != captureJob {
            for item in captures.values { item.discard() }
            captures.removeAll()
            captureJob=job
        }
        let key=kind=="prototype" ? kind : (origin ?? "")
        if captures[key] == nil {
            if kind=="actual" {
                for old in Array(captures.keys) where old != "prototype" { captures.removeValue(forKey:old)?.discard() }
            }
            captures[key]=ScreenCapture(html:html,origin:kind=="actual" ? origin : nil)
        }
        captures[key]?.show(p["scene"] as? String ?? "화면 비교") { [weak self] frame,error in
            self?.window.makeKeyAndOrderFront(nil)
            if let error=error { self?.reply(["id":id,"error":error]); return }
            guard var frame=frame else { self?.reply(["id":id,"value":false]); return }
            for k in ["id","index","revision","kind"] { frame[k]=p[k] }
            self?.forward(id,"screenStore",frame)
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.isFileURL == true,
              let body = message.body as? [String: Any], let id = body["id"] as? String,
              let method = body["method"] as? String else { return }
        let params = body["params"] as? [String: Any] ?? [:]
        switch method {
        case "captureScreen":
            if params["kind"] as? String == "prototype" {
                let key=UUID().uuidString
                prototypeRequests[key]=(id,params)
                forward(key,"screenPrototype",params)
            } else { openCapture(id,params,html:nil) }
        case "screenInfo","screenVerdict":
            forward(id,method,params)
        case "hostResources":
            resourceQueue.async {
                let sample = self.hostResources.sample()
                DispatchQueue.main.async { self.reply(["id": id, "value": sample]) }
            }
        case "gpuResources":
            gpuQueue.async {
                let sample = GPUResources.sample()
                DispatchQueue.main.async { self.reply(["id": id, "value": sample]) }
            }
        case "chooseProjectFolder":
            let panel = NSOpenPanel()
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.canCreateDirectories = true
            panel.allowsMultipleSelection = false
            panel.message = "프로젝트에서 사용할 폴더를 선택하세요. 연결한 뒤 수정 요청을 보내면 브레멘이 이 폴더의 파일을 생성하거나 수정할 수 있습니다."
            panel.prompt = "폴더 연결 허용"
            panel.beginSheetModal(for: window) { response in
                guard response == .OK, let url = panel.url else { self.reply(["id":id,"value":NSNull()]); return }
                self.forward(id, "nativeProjectFolder", ["path":url.path])
            }
        case "chooseTerminalFolder","chooseDataFolder":
            let panel = NSOpenPanel()
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.prompt = method == "chooseDataFolder" ? "동기화 폴더 선택" : "작업 폴더 선택"
            panel.beginSheetModal(for: window) { response in
                if response == .OK, let url = panel.url { self.reply(["id":id,"value":url.path]) }
                else { self.reply(["id":id,"value":NSNull()]) }
            }
        case "openProviderSetup":
            let guides = ["codex":"https://developers.openai.com/codex/cli/", "gpt":"https://developers.openai.com/codex/cli/",
                          "claude":"https://code.claude.com/docs/en/setup", "gemini":"https://antigravity.google/docs/cli/getting-started",
                          "cursor":"https://cursor.com/docs/cli/installation", "antigravity":"https://antigravity.google/docs/cli/",
                          "ollama":"https://ollama.com/download/mac"]
            guard let service = params["service"] as? String, let guide = guides[service],
                  let url = URL(string: guide), NSWorkspace.shared.open(url) else {
                reply(["id":id,"error":"설치 안내를 열 수 없습니다."]); return
            }
            reply(["id":id,"value":true])
        case "profileLogin","profileLogout","openConsole":
            pendingLogins.insert(id)
            forward(id, method, params)
        case "workOpen","workFolder","workCopy","workPrepare":
            reply(["id":id,"error":"이전 외부 전달 기능을 종료했습니다. 기존 답변은 가져올 수 있습니다."])
        case "openSource":
            pendingSourceOpens.insert(id)
            forward(id, method, params)
        case "chooseSkill":
            let panel = NSOpenPanel()
            panel.canChooseFiles = true
            panel.canChooseDirectories = true
            panel.prompt = "스킬 불러오기"
            panel.message = "SKILL.md, 스킬 폴더 또는 ZIP 패키지를 선택하세요."
            panel.beginSheetModal(for: window) { response in
                if response == .OK, let url = panel.url { self.forward(id, "previewSkillFile", ["path": url.path]) }
                else { self.reply(["id": id, "value": NSNull()]) }
            }
        case "chooseSources":
            let panel = NSOpenPanel()
            panel.canChooseFiles = true
            panel.canChooseDirectories = true
            panel.allowsMultipleSelection = true
            panel.prompt = "업무에 첨부"
            panel.beginSheetModal(for: window) { response in
                if response == .OK {
                    var request: [String: Any] = ["paths": panel.urls.map(\.path)]
                    if let key = params["attachment"] as? String { request["attachment"] = key }
                    self.forward(id, "import", request)
                }
                else { self.reply(["id": id, "value": NSNull()]) }
            }
        case "previewJobHTML":
            artifactActions[id] = method
            forward(id, "htmlPreview", params)
        case "previewArtifact","saveOneArtifact","previewApprovalArtifact":
            artifactActions[id] = method
            forward(id, method == "previewApprovalArtifact" ? "approvalArtifact" : "artifactData", params.merging(["preview":method != "saveOneArtifact"]) { _, new in new })
        case "officeMaintenance":
            maintenanceRequest = id
            forward(id, method, params)
        case "saveBrandLogo":
            let filename: String, type: UTType
            switch params["format"] as? String {
            case "png": filename = "bremen-1024.png"; type = .png
            case "zip": filename = "BREMEN-logos.zip"; type = .zip
            default: reply(["id":id,"error":"로고 파일 형식을 확인해 주세요."]); return
            }
            let source = resource.appendingPathComponent("ui/brand").appendingPathComponent(filename)
            let panel = NSSavePanel()
            panel.allowedContentTypes = [type]
            panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            panel.nameFieldStringValue = filename
            panel.prompt = "로고 저장"
            panel.beginSheetModal(for: window) { response in
                guard response == .OK, let url = panel.url else {
                    self.reply(["id":id,"value":false]); return
                }
                do {
                    try Data(contentsOf: source).write(to: url, options: .atomic)
                    self.reply(["id":id,"value":true])
                } catch {
                    self.reply(["id":id,"error":"로고를 저장하지 못했습니다. 저장 위치를 확인해 주세요."])
                }
            }
        case "backupOrganization":
            let panel = NSSavePanel()
            panel.nameFieldStringValue = "BREMEN-backup.sqlite3"
            panel.prompt = "백업 저장"
            panel.beginSheetModal(for: window) { response in
                if response == .OK, let url = panel.url { self.forward(id, "officeBackup", ["path":url.path]) }
                else { self.reply(["id":id,"value":NSNull()]) }
            }
        case "restoreOrganization":
            let panel = NSOpenPanel()
            panel.prompt = "다음 실행 시 복원"
            panel.message = "다음 실행 시 이 백업의 설정과 업무 기록을 사용합니다. 현재 사무실은 별도 백업으로 보관합니다."
            panel.beginSheetModal(for: window) { response in
                if response == .OK, let url = panel.url { self.forward(id, "officeRestore", ["path":url.path]) }
                else { self.reply(["id":id,"value":NSNull()]) }
            }
        case "saveArtifact":
            let panel = NSSavePanel()
            panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            let packaged=params["desktopApp"] as? Bool == true
            panel.nameFieldStringValue = (packaged ? "Application-" : "bremen-task-") + (params["number"] as? String ?? "output") + ".zip"
            if packaged { panel.message="압축을 풀고 앱을 열면 생성된 코드가 이 Mac에서 실행됩니다. 신뢰하는 결과만 여세요." }
            panel.prompt = "저장"
            panel.beginSheetModal(for: window) { response in
                if response == .OK, let url = panel.url, let job = params["id"] as? String {
                    self.forward(id, "export", ["id": job, "path": url.path, "desktopApp":packaged])
                } else { self.reply(["id": id, "value": NSNull()]) }
            }
        case "serviceStatus","dataList","dataSave","dataRemove","dataBrowse","dataColumns","dataPreview","dataAttach","dataDiscard","dataInstallOracle",
             "testPackageList","installTestPackages","checkSavedDraft",
             "snapshot", "connection", "configure", "personalInstructions", "dockOrder", "dockCollapsed", "detail", "recordReview", "conversation", "submit", "chatSend", "primarySend", "workReceive", "selectAnswer", "useAllAnswers", "publishComparison",
             "mcpList","mcpProbe","mcpSave","mcpManage","mcpDecision","roleSkills","workRoleSave","writeSkill","skillEditGet","skillUpdate",
             "importDroppedFile", "discardImport", "control", "file", "approvalFile", "projectGet", "projectSave", "projectManage", "moveThread", "threadManage",
             "discoverSkills", "previewInstalledSkill", "cancelSkillPreview", "registerSkill", "skillGroup", "defaultSkillGet",
             "profileSave", "profileRefresh", "planUsage", "planConfirm","terminalCreate","terminalPoll","terminalInput","terminalResize","terminalClose":
            forward(id, method, params)
        default:
            reply(["id": id, "error": "지원되지 않는 동작입니다."])
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let page = resource.appendingPathComponent("ui/index.html").standardizedFileURL
        decisionHandler(action.request.url?.standardizedFileURL == page ? .allow : .cancel)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWorkspace()
        return true
    }

    func applicationWillTerminate(_ notice: Notification) {
        closing = true
        // EOF lets the supervisor persist running stages before it stops.
        try? input.fileHandleForWriting.close()
    }
}

@main
enum OfficeLauncher {
    static func main() {
        if CommandLine.arguments.count == 4, CommandLine.arguments[1] == "--connection-key" {
            exit(connectionKey(CommandLine.arguments[2],CommandLine.arguments[3]))
        }
        if ["--render-pdf","--pdf-text"].contains(CommandLine.arguments.dropFirst().first ?? "") {
            let helper = Process()
            helper.executableURL = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/BremenPDF")
            helper.arguments = Array(CommandLine.arguments.dropFirst())
            helper.standardInput = FileHandle.standardInput
            helper.standardOutput = FileHandle.standardOutput
            helper.standardError = FileHandle.standardError
            do { try helper.run(); helper.waitUntilExit(); exit(helper.terminationStatus) }
            catch { FileHandle.standardError.write(Data(error.localizedDescription.utf8)); exit(1) }
        }
        let app = NSApplication.shared
        let delegate = OfficeApp()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }
}
